import os
import socket
import re
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication
from gui import automation, recording, secondscreen
from gui.launcher import DashboardTab, DeviceCombo, RecordingsTab, SecondScreenTab
from gui.processes import stop_process


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_device_selection_survives_refresh(self):
        combo = DeviceCombo()
        devices = [{"serial": s, "model": s} for s in ("first", "second")]
        combo.populate(devices)
        self.assertEqual(combo.selected_serial(), "first")
        combo.setCurrentIndex(1)
        combo.populate(devices)
        self.assertEqual(combo.selected_serial(), "second")
        combo.populate(devices[:1])
        self.assertEqual(combo.selected_serial(), "first")

    def test_invalid_bitrate_leaves_stream_stopped(self):
        tab = SecondScreenTab()
        tab.on_devices_updated([{"serial": "phone", "model": "phone"}])
        tab.bitrate_combo.setEditText("8M")
        tab._start()
        self.assertIsNone(tab._worker)
        self.assertTrue(tab.btn_toggle.isEnabled())
        self.assertIn("bitrate", tab.log_output.toPlainText())

    def test_partial_adb_setup_rolls_back_first_port(self):
        with patch.object(secondscreen, "_adb", side_effect=[(0, ""), (1, "failed"), (0, "")]) as adb:
            self.assertFalse(secondscreen.setup_adb_tunnel("phone")[0])
            adb.assert_called_with(["reverse", "--remove", "tcp:9765"], "phone")

    def test_input_disconnect_releases_drag(self):
        remote = Mock()
        rx = secondscreen.InputReceiver(remote)
        rx._running = True
        writer, reader = socket.socketpair()
        with writer:
            writer.sendall(b"1,10,20,300,200\n2,12,23,300,200\n")
            writer.shutdown(socket.SHUT_WR)
            rx._handle(reader)
        remote.release_button.assert_called_once()
        self.assertEqual(remote.move_and_click.call_count, 2)

    def test_failed_screenshot_creates_no_file(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(automation, "SCREENSHOTS_DIR", Path(tmp)):
            failed = Mock(returncode=1, stdout=b"", stderr=b"no device")
            with patch("subprocess.run", return_value=failed), self.assertRaisesRegex(RuntimeError, "no device"):
                automation.screenshot("missing")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_timed_recording_passes_duration_to_scrcpy(self):
        with patch.object(recording, "start_recording") as record:
            self.assertIs(automation.screen_record("phone", 3), record.return_value)
            record.assert_called_once_with("phone", extra_args=["--no-playback", "--time-limit=3"])

    def test_stop_reaps_child_and_is_repeatable(self):
        import subprocess
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"])
        try:
            stop_process(child)
            self.assertIsNotNone(child.returncode)
            stop_process(child)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()

    def test_hidden_tabs_suspend_refresh(self):
        for tab_type in (DashboardTab, RecordingsTab):
            with self.subTest(tab=tab_type.__name__):
                tab = tab_type()
                self.assertFalse(tab._visible_timer.isActive())
                tab.show()
                self.assertTrue(tab._visible_timer.isActive())
                tab.hide()
                self.assertFalse(tab._visible_timer.isActive())

    def test_reconnect_cancels_pending_unplug_check(self):
        tab = SecondScreenTab()
        tab._running = True
        tab._stream_serial = "phone"
        tab.on_devices_updated([])
        self.assertTrue(tab._verify_timer.isActive())
        tab.on_devices_updated([{"serial": "phone", "model": "phone", "state": "device"}])
        self.assertFalse(tab._verify_timer.isActive())
        self.assertEqual(tab._missing_refreshes, 0)
        with patch.object(tab, "_stop") as stop:
            tab.on_devices_updated([])
            tab._verify_timer.stop()  # confirmation snapshot after grace period
            tab.on_devices_updated([])
            stop.assert_called_once()

    def test_static_source_replays_a_decodable_frame_on_each_join(self):
        if not all(secondscreen.check_dependencies().values()):
            self.skipTest("GStreamer capture plugins unavailable")
        from gi.repository import Gst
        parse_launch = Gst.parse_launch

        def still_source(description):
            # Keep the capture stream open after a single raw picture.
            pipeline = parse_launch(re.sub(r"pipewiresrc .*?max-framerate=60/1",
                "appsrc name=still is-live=true format=time "
                "caps=video/x-raw,format=I420,width=320,height=240,framerate=0/1", description))
            still = pipeline.get_by_name("still")
            def first_picture(source, _length):
                source.disconnect(handler)
                source.emit("push-buffer", Gst.Buffer.new_allocate(None, 320 * 240 * 3 // 2, None))
            handler = still.connect("need-data", first_picture)
            return pipeline

        server = secondscreen.H264Server(0, 60, 4000, 320, 240)
        self.addCleanup(server.stop)
        with patch.object(Gst, "parse_launch", still_source), patch.object(secondscreen, "VIDEO_PORT", 0):
            ok, message = server.start()
        self.assertTrue(ok, message)
        address = server._server_sock.getsockname()
        for _ in range(3):
            with socket.create_connection(address, timeout=2) as conn, conn.makefile("rb") as stream:
                size, = struct.unpack(">I", stream.read(4))
                frame = stream.read(size)
                types = {unit[0] & 31 for unit in re.split(b"\x00\x00(?:\x00)?\x01", frame) if unit}
                self.assertTrue({7, 8, 5} <= types, "Each join needs SPS, PPS and IDR")
        server.stop()
        self.assertFalse(server._acceptor.is_alive())
        self.assertFalse(server._reader.is_alive())
        self.assertFalse(server._clients)
