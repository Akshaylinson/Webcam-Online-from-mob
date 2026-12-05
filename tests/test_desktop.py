import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication
from gui import automation, recording, secondscreen
from gui.launcher import DeviceCombo, SecondScreenTab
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
