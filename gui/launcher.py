import sys
import subprocess
import os
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QListWidget, QListWidgetItem, QTabWidget,
    QLineEdit, QFormLayout, QSpinBox, QCheckBox, QComboBox,
    QTextEdit, QGroupBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QFileDialog, QDialog, QScrollArea, QSystemTrayIcon, QMenu
)
from PyQt6.QtCore import Qt, QTimer, QThread, QProcess, pyqtSignal
from PyQt6.QtGui import QFont, QColor, QPixmap, QIcon, QPalette, QAction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gui.discovery import ADB, list_devices, connect_wifi, disconnect
from gui.profiles import get_profile, save_profile, all_profiles, delete_profile
from gui.processes import stop_process
from gui import dashboard, recording, webcam, automation, secondscreen


# ── Shared device list (broadcast to all tabs) ───────────

class DiscoveryWorker(QThread):
    devices_found = pyqtSignal(list)

    def run(self):
        self.devices_found.emit(list_devices())


class DeviceCombo(QComboBox):
    """A combo box that always shows live connected devices."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._devices: list[dict] = []
        self.setMinimumWidth(220)
        self.setPlaceholderText("No devices found")

    def populate(self, devices: list[dict]):
        if devices == self._devices:
            return
        current = self.currentData()
        self._devices = devices
        self.clear()
        for d in devices:
            label = f"{d['model']}  [{d['serial']}]"
            self.addItem(label, userData=d["serial"])
        # restore previous selection if still present
        for i in range(self.count()):
            if self.itemData(i) == current:
                self.setCurrentIndex(i)
                break
        else:
            if self.count():
                self.setCurrentIndex(0)

    def selected_serial(self) -> str:
        return self.currentData() or ""


# ── Devices Tab ──────────────────────────────────────────────────────────────

class VisibleRefreshTab(QWidget):
    """Refresh immediately on display and poll only while the tab is visible."""

    def set_visible_refresh(self, interval, refresh):
        self._visible_timer = QTimer(self)
        self._visible_timer.setInterval(interval)
        self._visible_timer.timeout.connect(refresh)
        self._refresh_visible = refresh

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_visible()
        self._visible_timer.start()

    def hideEvent(self, event):
        self._visible_timer.stop()
        super().hideEvent(event)


class DevicesTab(VisibleRefreshTab):
    devices_updated = pyqtSignal(list)   # broadcast to other tabs
    recording_saved = pyqtSignal(str)    # path of completed/started recording

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)

        # WiFi connect bar
        wifi_box = QGroupBox("Connect via WiFi")
        wifi_layout = QHBoxLayout(wifi_box)
        self.ip_input = QLineEdit()
        self.ip_input.setPlaceholderText("192.168.1.x")
        self.port_input = QSpinBox()
        self.port_input.setRange(1, 65535)
        self.port_input.setValue(5555)
        self.port_input.setMinimumWidth(78)
        btn_wifi = QPushButton("Connect")
        btn_wifi.clicked.connect(self._connect_wifi)
        btn_scan = QPushButton("🔍 Scan Network")
        btn_scan.clicked.connect(self._scan_wifi)
        wifi_layout.addWidget(QLabel("IP:"))
        wifi_layout.addWidget(self.ip_input)
        wifi_layout.addWidget(QLabel("Port:"))
        wifi_layout.addWidget(self.port_input)
        wifi_layout.addWidget(btn_wifi)
        wifi_layout.addWidget(btn_scan)
        layout.addWidget(wifi_box)

        # Device list
        layout.addWidget(QLabel("Connected Devices:"))
        self.device_list = QListWidget()
        self.device_list.setMinimumHeight(150)
        layout.addWidget(self.device_list)

        # Action buttons
        btn_row = QHBoxLayout()
        self.btn_refresh    = QPushButton("⟳ Refresh")
        self.btn_mirror     = QPushButton("▶ Launch Mirror")
        self.btn_record     = QPushButton("⏺ Record Session")
        self.btn_sched      = QPushButton("⏱ Scheduled Record")
        self.btn_disconnect = QPushButton("✕ Disconnect")

        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_mirror.clicked.connect(self._toggle_mirror)
        self.btn_record.clicked.connect(self._toggle_record)
        self.btn_sched.clicked.connect(self._toggle_scheduled)
        self.btn_disconnect.clicked.connect(self._disconnect)

        for b in [self.btn_refresh, self.btn_mirror, self.btn_record,
                  self.btn_sched, self.btn_disconnect]:
            btn_row.addWidget(b)
        layout.addLayout(btn_row)

        # Scheduled recording duration
        sched_row = QHBoxLayout()
        sched_row.addWidget(QLabel("Scheduled duration (sec):"))
        self.sched_spin = QSpinBox()
        self.sched_spin.setRange(5, 86400)
        self.sched_spin.setValue(60)
        self.sched_spin.setMinimumWidth(80)
        sched_row.addWidget(self.sched_spin)
        sched_row.addStretch()
        layout.addLayout(sched_row)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        # active recording handles: {serial: (Popen, path)}
        self._recordings: dict[str, tuple] = {}
        self._scheduled: dict[str, tuple] = {}  # {serial: (Popen, path)}
        self.device_list.currentItemChanged.connect(self._update_buttons)
        self._worker = None

        self.set_visible_refresh(3000, self._update_buttons)
        self._closing = False
        self._refresh_pending = False
        self._tracker = QProcess(self)
        self._tracker.readyReadStandardOutput.connect(self._device_change)
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.setInterval(3000)
        self._retry.timeout.connect(self._start_tracker)
        self._tracker.finished.connect(self._tracker_stopped)
        self._tracker.errorOccurred.connect(self._tracker_stopped)
        self._start_tracker()

    def _start_tracker(self):
        self.refresh()
        self._tracker.start(ADB, ["track-devices", "-l"])

    def _tracker_stopped(self, *_):
        if not self._closing:
            self._retry.start()

    def _device_change(self):
        # The tracker can split or combine notifications. One fresh snapshot
        # after the latest notification is sufficient for all tabs.
        self._tracker.readAllStandardOutput()
        self.refresh()

    def stop_discovery(self):
        self._closing = True
        self._retry.stop()
        if self._tracker.state() != QProcess.ProcessState.NotRunning:
            self._tracker.kill()
            self._tracker.waitForFinished(1000)

    def refresh(self):
        if self._closing:
            return
        if self._worker is not None:
            self._refresh_pending = True
            return
        self._worker = DiscoveryWorker()
        self._worker.devices_found.connect(self._populate)
        self._worker.finished.connect(self._discovery_finished)
        self._worker.start()

    def _discovery_finished(self):
        self._worker.deleteLater()
        self._worker = None
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh()

    def _populate(self, devices: list):
        current = self._selected_serial()
        self.device_list.clear()
        for d in devices:
            label = f"{d['model']}  [{d['serial']}]  {d['state']}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, d["serial"])
            if d["state"] == "device":
                item.setForeground(QColor("#2ecc71"))
            self.device_list.addItem(item)
            if d["serial"] == current:
                self.device_list.setCurrentItem(item)
        self._update_buttons()
        self.status_label.setText(f"{len(devices)} device(s) found")
        self.devices_updated.emit(devices)

    def _selected_serial(self) -> str | None:
        item = self.device_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _update_buttons(self):
        serial = self._selected_serial()
        active = serial in dashboard.active_sessions()
        self.btn_mirror.setText("⏹ Stop Mirror" if active else "▶ Launch Mirror")
        item = self._recordings.get(serial)
        recording_now = item is not None and item[0].poll() is None
        self.btn_record.setText("⏹ Stop Recording" if recording_now else "⏺ Record Session")
        sched = self._scheduled.get(serial)
        sched_now = sched is not None and sched[0].poll() is None
        self.btn_sched.setText("⏹ Stop Scheduled" if sched_now else "⏱ Scheduled Record")

    def _connect_wifi(self):
        ip = self.ip_input.text().strip()
        port = self.port_input.value()
        if not ip:
            return
        ok, msg = connect_wifi(ip, port)
        self.status_label.setText(msg)
        self.refresh()

    def _scan_wifi(self):
        ip = self.ip_input.text().strip()
        if not ip:
            self.status_label.setText("Enter a base IP to scan (e.g. 192.168.1.1)")
            return
        self.status_label.setText("Scanning network… (this may take a few seconds)")
        from gui.discovery import scan_wifi_range
        port = self.port_input.value()
        found = scan_wifi_range(ip, port)
        if found:
            self.status_label.setText(f"Found: {', '.join(found)}")
        else:
            self.status_label.setText("No ADB devices found on subnet")
        self.refresh()

    def _toggle_mirror(self):
        serial = self._selected_serial()
        if not serial:
            self.status_label.setText("Select a device first")
            return
        if serial in dashboard.active_sessions():
            dashboard.stop(serial)
            self.btn_mirror.setText("▶ Launch Mirror")
            self.status_label.setText(f"Mirror stopped for {serial}")
        else:
            dashboard.launch(serial)
            self.btn_mirror.setText("⏹ Stop Mirror")
            self.status_label.setText(f"Mirror launched for {serial}")

    def _toggle_record(self):
        serial = self._selected_serial()
        if not serial:
            self.status_label.setText("Select a device first")
            return
        if serial in self._recordings and self._recordings[serial][0].poll() is None:
            proc, path = self._recordings.pop(serial)
            stop_process(proc)
            self.btn_record.setText("⏺ Record Session")
            self.status_label.setText(f"Recording saved: {path}")
            self.recording_saved.emit(path)
        else:
            proc, path = recording.start_recording(serial)
            self._recordings[serial] = (proc, path)
            self.btn_record.setText("⏹ Stop Recording")
            self.status_label.setText(f"Recording → {path}")

    def _toggle_scheduled(self):
        serial = self._selected_serial()
        if not serial:
            self.status_label.setText("Select a device first")
            return
        if serial in self._scheduled and self._scheduled[serial][0].poll() is None:
            proc, path = self._scheduled.pop(serial)
            stop_process(proc)
            self.btn_sched.setText("⏱ Scheduled Record")
            self.status_label.setText(f"Scheduled recording stopped: {path}")
            self.recording_saved.emit(path)
        else:
            duration = self.sched_spin.value()
            proc, path = recording.start_scheduled_recording(serial, duration)
            self._scheduled[serial] = (proc, path)
            self.btn_sched.setText("⏹ Stop Scheduled")
            self.status_label.setText(f"Scheduled {duration}s recording → {path}")
            self.recording_saved.emit(path)

    def _disconnect(self):
        serial = self._selected_serial()
        if not serial:
            self.status_label.setText("Select a device first")
            return
        disconnect(serial)
        self.status_label.setText(f"Disconnected {serial}")
        self.refresh()


# ── Dashboard Tab ────────────────────────────────────────────────────────────

class DashboardTab(VisibleRefreshTab):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Active Mirror Sessions"))

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Device Serial", "Status", "Action"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)

        btn_row = QHBoxLayout()
        btn_refresh  = QPushButton("⟳ Refresh")
        btn_stop_all = QPushButton("⏹ Stop All")
        btn_refresh.clicked.connect(self.refresh)
        btn_stop_all.clicked.connect(self._stop_all)
        btn_row.addWidget(btn_refresh)
        btn_row.addWidget(btn_stop_all)
        layout.addLayout(btn_row)

        self.set_visible_refresh(2000, self.refresh)

    def refresh(self):
        sessions = dashboard.active_sessions()
        self.table.setRowCount(len(sessions))
        for row, (serial, proc) in enumerate(sessions.items()):
            self.table.setItem(row, 0, QTableWidgetItem(serial))
            status = "🟢 running" if proc.poll() is None else "🔴 stopped"
            self.table.setItem(row, 1, QTableWidgetItem(status))
            btn = QPushButton("⏹ Stop")
            btn.clicked.connect(lambda _, s=serial: self._stop(s))
            self.table.setCellWidget(row, 2, btn)

    def _stop(self, serial: str):
        dashboard.stop(serial)
        self.refresh()

    def _stop_all(self):
        dashboard.stop_all()
        self.refresh()


# ── Profiles Tab ─────────────────────────────────────────────────────────────

class ProfilesTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)

        # Left: saved profiles list
        left = QVBoxLayout()
        left.addWidget(QLabel("Saved Profiles"))
        self.profile_list = QListWidget()
        self.profile_list.currentTextChanged.connect(self._load_profile)
        left.addWidget(self.profile_list)
        btn_del = QPushButton("🗑 Delete Profile")
        btn_del.clicked.connect(self._delete)
        left.addWidget(btn_del)
        layout.addLayout(left)

        # Right: settings form
        right = QVBoxLayout()
        form = QFormLayout()

        self.device_combo = DeviceCombo()
        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(1, 120)
        self.fps_spin.setValue(60)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(0, 4096)
        self.size_spin.setValue(0)
        self.size_spin.setSpecialValueText("No limit")
        self.bitrate_input = QLineEdit("8M")
        self.stay_awake = QCheckBox()

        form.addRow("Device:", self.device_combo)
        form.addRow("Max FPS:", self.fps_spin)
        form.addRow("Max Size (px):", self.size_spin)
        form.addRow("Bitrate:", self.bitrate_input)
        form.addRow("Stay Awake:", self.stay_awake)
        right.addLayout(form)

        btn_save = QPushButton("💾 Save Profile")
        btn_save.clicked.connect(self._save)
        right.addWidget(btn_save)
        layout.addLayout(right)

        self._refresh_list()

    def on_devices_updated(self, devices: list):
        self.device_combo.populate(devices)

    def _refresh_list(self):
        self.profile_list.clear()
        for serial in all_profiles():
            self.profile_list.addItem(serial)

    def _load_profile(self, serial: str):
        if not serial:
            return
        p = get_profile(serial)
        # select matching device in combo if present
        for i in range(self.device_combo.count()):
            if self.device_combo.itemData(i) == serial:
                self.device_combo.setCurrentIndex(i)
                break
        self.fps_spin.setValue(p.get("max_fps", 60))
        self.size_spin.setValue(p.get("max_size") or 0)
        self.bitrate_input.setText(p.get("bitrate", "8M"))
        self.stay_awake.setChecked(p.get("stay_awake", False))

    def _save(self):
        serial = self.device_combo.selected_serial()
        if not serial:
            return
        save_profile(serial, {
            "max_fps": self.fps_spin.value(),
            "max_size": self.size_spin.value() or None,
            "bitrate": self.bitrate_input.text().strip(),
            "stay_awake": self.stay_awake.isChecked(),
        })
        self._refresh_list()

    def _delete(self):
        item = self.profile_list.currentItem()
        if item:
            delete_profile(item.text())
            self._refresh_list()


# ── Webcam Tab ───────────────────────────────────────────────────────────────

class WebcamTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.device_combo = DeviceCombo()

        self.v4l2_combo = QComboBox()
        v4l2_devices = webcam.list_v4l2_devices() or ["/dev/video10"]
        self.v4l2_combo.addItems(v4l2_devices)
        # default to the loopback device (video10) if present
        loopback_idx = next((i for i, d in enumerate(v4l2_devices) if "10" in d), 0)
        self.v4l2_combo.setCurrentIndex(loopback_idx)

        self.camera_combo = QComboBox()
        self.camera_combo.addItems(["back", "front"])

        # camera ID — leave blank to use facing, or enter 0/1/2 explicitly
        self.camera_id_input = QLineEdit()
        self.camera_id_input.setPlaceholderText("leave blank to use facing above")

        self.codec_combo = QComboBox()
        self.codec_combo.addItems(["h264", "h265", "av1"])

        self.size_combo = QComboBox()
        self.size_combo.addItems(["1280", "1920", "720", "480"])
        self.size_combo.setEditable(True)

        self.bitrate_combo = QComboBox()
        self.bitrate_combo.addItems(["2M", "4M", "8M", "1M"])
        self.bitrate_combo.setEditable(True)

        self.preview_combo = QComboBox()
        self.preview_combo.addItems(["No Preview (default)", "Show Preview Window"])

        self.torch_check = QCheckBox("Enable torch while streaming")
        self.torch_check.setChecked(False)
        self.torch_check.setToolTip("Turns the camera flash/torch on when webcam starts, off when it stops")

        form.addRow("Device:", self.device_combo)
        form.addRow("v4l2 Sink:", self.v4l2_combo)
        form.addRow("Camera Facing:", self.camera_combo)
        form.addRow("Camera ID (override):", self.camera_id_input)
        form.addRow("Video Codec:", self.codec_combo)
        form.addRow("Max Size (px):", self.size_combo)
        form.addRow("Bitrate:", self.bitrate_combo)
        form.addRow("Webcam Preview:", self.preview_combo)
        form.addRow("Torch:", self.torch_check)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_load      = QPushButton("⚙ Load v4l2loopback")
        btn_reload    = QPushButton("↺ Reload Module")
        btn_list_cams = QPushButton("🔍 List Cameras")
        self.btn_webcam = QPushButton("▶ Start Webcam")
        btn_load.clicked.connect(self._load_module)
        btn_reload.clicked.connect(self._reload_module)
        btn_list_cams.clicked.connect(self._list_cameras)
        self.btn_webcam.clicked.connect(self._toggle_webcam)
        for b in [btn_load, btn_reload, btn_list_cams, self.btn_webcam]:
            btn_row.addWidget(b)
        layout.addLayout(btn_row)

        self.status = QLabel("")
        layout.addWidget(self.status)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QFont("Monospace", 9))
        self.log.setMaximumHeight(120)
        layout.addWidget(self.log)

        self._proc = None

    def on_devices_updated(self, devices: list):
        self.device_combo.populate(devices)

    def _load_module(self):
        ok, msg = webcam.ensure_v4l2loopback(reload=False)
        self.status.setText(msg)
        self._refresh_v4l2_devices()

    def _reload_module(self):
        ok, msg = webcam.ensure_v4l2loopback(reload=True)
        self.status.setText(msg)
        self._refresh_v4l2_devices()

    def _refresh_v4l2_devices(self):
        devices = webcam.list_v4l2_devices() or ["/dev/video10"]
        self.v4l2_combo.clear()
        self.v4l2_combo.addItems(devices)
        loopback_idx = next((i for i, d in enumerate(devices) if "10" in d), 0)
        self.v4l2_combo.setCurrentIndex(loopback_idx)

    def _list_cameras(self):
        serial = self.device_combo.selected_serial()
        if not serial:
            self.status.setText("Select a device first")
            return
        self.status.setText("Querying cameras…")
        out = webcam.list_cameras(serial)
        self.log.setPlainText(out)
        self.status.setText("Done — see camera IDs below, enter one in Camera ID field")

    def _toggle_webcam(self):
        if self._proc and self._proc.poll() is None:
            stop_process(self._proc)
            self._proc = None
            self.btn_webcam.setText("▶ Start Webcam")
            self.status.setText("Webcam stopped")
            # turn torch off when stopping
            serial = self.device_combo.selected_serial()
            if serial and self.torch_check.isChecked():
                webcam.toggle_torch(serial, False)
        else:
            self._start()
            if self._proc:
                self.btn_webcam.setText("⏹ Stop Webcam")

    def _start(self):
        serial = self.device_combo.selected_serial()
        if not serial:
            self.status.setText("Select a device first")
            return
        preview = self.preview_combo.currentIndex() == 1
        self._proc = webcam.start_webcam(
            serial,
            v4l2_sink=self.v4l2_combo.currentText(),
            camera=self.camera_combo.currentText(),
            camera_id=self.camera_id_input.text().strip(),
            codec=self.codec_combo.currentText(),
            max_size=self.size_combo.currentText(),
            bitrate=self.bitrate_combo.currentText(),
            preview=preview,
        )
        if self.torch_check.isChecked():
            ok, msg = webcam.toggle_torch(serial, True)
            if not ok:
                self.log.append(f"Torch: {msg}")
        self.status.setText(
            f"Streaming → {self.v4l2_combo.currentText()}  "
            f"[codec={self.codec_combo.currentText()} "
            f"size={self.size_combo.currentText()} "
            f"bitrate={self.bitrate_combo.currentText()}]"
        )

    def _stop(self):
        if self._proc and self._proc.poll() is None:
            stop_process(self._proc)
            self._proc = None
            self.status.setText("Webcam stopped")
        else:
            self.status.setText("No active webcam stream")


# ── Recordings Tab ───────────────────────────────────────────────────────────

class RecordingsTab(VisibleRefreshTab):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel(f"Saved recordings in: {recording.RECORDINGS_DIR}"))

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["File", "Size (MB)", "Created", "Action"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)

        btn_row = QHBoxLayout()
        btn_refresh = QPushButton("⟳ Refresh")
        btn_open    = QPushButton("📂 Open Folder")
        btn_refresh.clicked.connect(self.refresh)
        btn_open.clicked.connect(self._open_folder)
        btn_row.addWidget(btn_refresh)
        btn_row.addWidget(btn_open)
        layout.addLayout(btn_row)

        self.set_visible_refresh(5000, self.refresh)

    def refresh(self):
        recs = recording.list_recordings()
        self.table.setRowCount(len(recs))
        for row, r in enumerate(recs):
            self.table.setItem(row, 0, QTableWidgetItem(r["name"]))
            self.table.setItem(row, 1, QTableWidgetItem(str(r["size_mb"])))
            self.table.setItem(row, 2, QTableWidgetItem(r["created"]))
            btn = QPushButton("▶ Play")
            btn.clicked.connect(lambda _, p=r["path"]: self._play(p))
            self.table.setCellWidget(row, 3, btn)

    def _play(self, path: str):
        # Try mpv first (better for video), fall back to xdg-open
        for player in (["mpv", path], ["xdg-open", path]):
            try:
                subprocess.Popen(player, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except FileNotFoundError:
                continue

    def _open_folder(self):
        import subprocess as sp
        sp.Popen(["xdg-open", str(recording.RECORDINGS_DIR)])


# ── Automation Tab ───────────────────────────────────────────────────────────

PRESET_COMMANDS = [
    ("-- select a preset --", ""),
    ("Battery status",           "dumpsys battery"),
    ("Device info",              "getprop ro.product.model"),
    ("Android version",          "getprop ro.build.version.release"),
    ("Screen resolution",        "wm size"),
    ("Screen density",           "wm density"),
    ("List running apps",        "dumpsys activity activities | grep mResumedActivity"),
    ("Available storage",        "df /sdcard"),
    ("Network interfaces",       "ip addr show"),
    ("WiFi info",                "dumpsys wifi | grep mWifiInfo"),
    ("Clear app cache (enter pkg)", "pm clear <package>"),
    ("Force stop app (enter pkg)",  "am force-stop <package>"),
    ("Enable airplane mode",     "settings put global airplane_mode_on 1"),
    ("Disable airplane mode",    "settings put global airplane_mode_on 0"),
    ("Reboot device",            "reboot"),
]


class AutomationTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)

        # ── What is this tab? ────────────────────────────────────────────────
        info = QGroupBox("ℹ What is the Automation tab?")
        info_layout = QVBoxLayout(info)
        info_text = QLabel(
            "The Automation tab lets you control your Android device directly from your desktop "
            "without touching the phone:\n\n"
            "• 📷 Screenshot — capture the phone screen and save it to ~/scrcpy-screenshots/\n"
            "• ▶ Run Shell — run any ADB shell command (use presets or type your own)\n"
            "• 📦 Install APK — sideload any .apk file directly onto the device\n"
            "• 📋 List Packages — see every installed app's package name\n\n"
            "APK install lets you push apps that aren't on the Play Store — useful for testing "
            "your own builds, installing modded apps, or deploying enterprise apps."
        )
        info_text.setWordWrap(True)
        info_layout.addWidget(info_text)
        layout.addWidget(info)

        # ── Device + controls ────────────────────────────────────────────────
        form = QFormLayout()
        self.device_combo = DeviceCombo()

        # Preset shell commands dropdown
        self.preset_combo = QComboBox()
        for label, _ in PRESET_COMMANDS:
            self.preset_combo.addItem(label)
        self.preset_combo.currentIndexChanged.connect(self._apply_preset)

        self.shell_input = QLineEdit()
        self.shell_input.setPlaceholderText("or type any adb shell command")

        self.apk_input = QLineEdit()
        self.apk_input.setPlaceholderText("/path/to/app.apk")
        btn_browse = QPushButton("Browse…")
        btn_browse.clicked.connect(self._browse_apk)
        apk_row = QHBoxLayout()
        apk_row.addWidget(self.apk_input)
        apk_row.addWidget(btn_browse)

        form.addRow("Device:", self.device_combo)
        form.addRow("Preset Command:", self.preset_combo)
        form.addRow("Shell Command:", self.shell_input)
        form.addRow("APK Path:", apk_row)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_screenshot = QPushButton("📷 Screenshot")
        btn_shell      = QPushButton("▶ Run Shell")
        btn_install    = QPushButton("📦 Install APK")
        btn_packages   = QPushButton("📋 List Packages")
        btn_clear      = QPushButton("🗑 Clear Output")
        btn_screenshot.clicked.connect(self._screenshot)
        btn_shell.clicked.connect(self._shell)
        btn_install.clicked.connect(self._install)
        btn_packages.clicked.connect(self._packages)
        btn_clear.clicked.connect(lambda: self.output.clear())
        for b in [btn_screenshot, btn_shell, btn_install, btn_packages, btn_clear]:
            btn_row.addWidget(b)
        layout.addLayout(btn_row)

        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(QFont("Monospace", 9))
        layout.addWidget(self.output)

    def on_devices_updated(self, devices: list):
        self.device_combo.populate(devices)

    def _apply_preset(self, index: int):
        _, cmd = PRESET_COMMANDS[index]
        if cmd:
            self.shell_input.setText(cmd)

    def _browse_apk(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select APK", "", "APK Files (*.apk)")
        if path:
            self.apk_input.setText(path)

    def _serial(self) -> str:
        return self.device_combo.selected_serial()

    def _log(self, text: str):
        self.output.append(text + "\n")

    def _screenshot(self):
        s = self._serial()
        if not s:
            self._log("⚠ Select a device first")
            return
        self._log(f"Taking screenshot on {s}…")
        try:
            path = automation.screenshot(s)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            self._log(f"Screenshot failed: {error}")
            return
        self._log(f"✅ Screenshot saved: {path}")
        self._show_screenshot(path)

    def _show_screenshot(self, path: str):
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Screenshot — {os.path.basename(path)}")
        dlg.resize(540, 960)
        layout = QVBoxLayout(dlg)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        img_label = QLabel()
        img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pixmap = QPixmap(path)
        if not pixmap.isNull():
            img_label.setPixmap(pixmap.scaled(
                520, 900,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            ))
        else:
            img_label.setText("Could not load image")
        scroll.setWidget(img_label)
        layout.addWidget(scroll)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(dlg.accept)
        layout.addWidget(btn_close)
        dlg.exec()

    def _shell(self):
        s = self._serial()
        cmd = self.shell_input.text().strip()
        if not s:
            self._log("⚠ Select a device first")
            return
        if not cmd:
            self._log("⚠ Enter a shell command")
            return
        code, out = automation.shell(s, cmd)
        self._log(f"$ {cmd}\n{out}\n[exit {code}]")

    def _install(self):
        s = self._serial()
        apk = self.apk_input.text().strip()
        if not s:
            self._log("⚠ Select a device first")
            return
        if not apk:
            self._log("⚠ Enter or browse to an APK path")
            return
        self._log(f"Installing {apk} on {s}…")
        code, out = automation.install_apk(s, apk)
        self._log(f"{'✅' if code == 0 else '❌'} {out} [exit {code}]")

    def _packages(self):
        s = self._serial()
        if not s:
            self._log("⚠ Select a device first")
            return
        self._log(f"Fetching packages on {s}…")
        pkgs = automation.list_packages(s)
        self._log(f"Found {len(pkgs)} packages:\n" + "\n".join(pkgs))


# ── Second Screen Worker ─────────────────────────────────────────────────────

class SecondScreenWorker(QThread):
    log_line = pyqtSignal(str)
    finished = pyqtSignal(bool, str)

    def __init__(self, serial, width, height, fps, bitrate):
        super().__init__()
        self.serial = serial
        self.width = width
        self.height = height
        self.fps = fps
        self.bitrate = bitrate

    def run(self):
        import traceback
        try:
            self.log_line.emit("Starting GNOME virtual display…")
            ok, msg = secondscreen.start_second_screen(
                serial=self.serial,
                width=self.width,
                height=self.height,
                fps=self.fps,
                bitrate_kbps=self.bitrate,
            )
            self.log_line.emit(f"      {msg}")
            if not ok:
                self.finished.emit(False, msg)
                return
            if msg == "NEEDS_INSTALL":
                self.finished.emit(True, "NEEDS_INSTALL")
                return
            self.finished.emit(True, msg)
        except Exception:
            err = traceback.format_exc()
            self.log_line.emit(f"Exception:\n{err}")
            self.finished.emit(False, err.splitlines()[-1])


# ── Second Screen Tab ─────────────────────────────────────────────────────────

class SecondScreenTab(QWidget):
    verify_device = pyqtSignal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)

        deps = secondscreen.check_dependencies()
        missing = [k for k, v in deps.items() if not v]

        # Info banner
        banner = QLabel(
            "📱 Second Screen — streams your Linux desktop to the Droidcast Android app\n"
            "Connect phone via USB or WiFi ADB. No browser, no URL needed."
        )
        banner.setWordWrap(True)
        banner.setStyleSheet("background:#1a2a1a; padding:10px; border-radius:6px;")
        layout.addWidget(banner)

        if missing:
            dep_label = QLabel(
                f"⚠ Missing: {', '.join(missing)} — "
                f"run: sudo apt install python3-gi gir1.2-gstreamer-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-ugly gstreamer1.0-pipewire"
            )
            dep_label.setWordWrap(True)
            dep_label.setStyleSheet("background:#3a1a1a; padding:8px; border-radius:4px;")
            layout.addWidget(dep_label)

        # Settings form
        form = QFormLayout()
        self.device_combo = DeviceCombo()

        self.res_combo = QComboBox()
        self.res_combo.addItems([
            "1920x1080  (landscape — full HD)",
            "1280x720   (landscape — lower load) ★ recommended",
            "960x540    (landscape — large UI)",
            "854x480    (landscape — very large UI)",
            "1080x1920  (portrait — full HD)",
            "720x1280   (portrait)",
            "540x960    (portrait — large UI)",
            "480x854    (portrait — very large UI)",
            "1200x2000  (portrait — large tablet)",
        ])
        self._resolutions = [
            (1920,1080),(1280,720),(960,540),(854,480),
            (1080,1920),(720,1280),(540,960),(480,854),(1200,2000),
        ]

        self.res_combo.setCurrentIndex(1)

        self.fps_combo = QComboBox()
        self.fps_combo.addItems(["60", "30", "24", "15"])

        self.bitrate_combo = QComboBox()
        self.bitrate_combo.addItems(["8000", "4000", "2000", "1000"])
        self.bitrate_combo.setEditable(True)

        form.addRow("Device:",    self.device_combo)
        form.addRow("Resolution:", self.res_combo)
        form.addRow("FPS:",        self.fps_combo)
        form.addRow("Bitrate (kbps):", self.bitrate_combo)
        layout.addLayout(form)

        # Main control buttons
        btn_row = QHBoxLayout()
        self.btn_toggle = QPushButton("▶ Start Second Screen")
        btn_install     = QPushButton("📦 Install App on Phone")
        self.btn_toggle.clicked.connect(self._toggle)
        btn_install.clicked.connect(self._install_app)
        btn_row.addWidget(self.btn_toggle)
        btn_row.addWidget(btn_install)
        layout.addLayout(btn_row)

        # Quick-launch apps onto the virtual display
        launch_box = QGroupBox("Launch a Desktop App")
        launch_box.setToolTip("Drag the app window onto the phone display")
        launch_layout = QVBoxLayout(launch_box)
        info_label = QLabel(
            "ℹ  Drag a window across the shared edge shown in GNOME Settings → Displays.\n"
            "   Touch the phone to click or drag. Use Android Back for connection controls."
        )
        info_label.setWordWrap(True)
        info_label.setStyleSheet("color:#aaddaa; font-size:11px;")
        launch_layout.addWidget(info_label)

        quick_row1 = QHBoxLayout()
        for label, cmd in [
            ("🌐 Chrome",   ["google-chrome"]),
            ("🦊 Firefox",  ["firefox"]),
            ("📁 Files",    ["nautilus", "--no-desktop"]),
            ("💻 Terminal", ["xterm"]),
        ]:
            b = QPushButton(label)
            b.clicked.connect(lambda _, c=cmd: self._quick_launch(c))
            quick_row1.addWidget(b)
        launch_layout.addLayout(quick_row1)

        custom_row = QHBoxLayout()
        self.custom_cmd = QLineEdit()
        self.custom_cmd.setPlaceholderText("custom command, e.g. gedit or vlc")
        btn_custom = QPushButton("▶ Run")
        btn_custom.clicked.connect(self._launch_custom)
        custom_row.addWidget(self.custom_cmd)
        custom_row.addWidget(btn_custom)
        launch_layout.addLayout(custom_row)
        layout.addWidget(launch_box)

        # Build instructions
        build_box = QGroupBox("First-time setup — build the Android app")
        build_layout = QVBoxLayout(build_box)
        build_label = QLabel(
            "Run once to build the Droidcast receiver APK:\n"
            "  cd android && ./gradlew assembleDebug\n\n"
            "Then click 'Install App on Phone' above (phone must be connected via USB)."
        )
        build_label.setFont(QFont("Monospace", 9))
        build_label.setStyleSheet("color:#aaddaa;")
        build_layout.addWidget(build_label)
        self.btn_build = QPushButton("🔨 Build APK Now")
        self.btn_build.clicked.connect(self._build_apk)
        build_layout.addWidget(self.btn_build)
        layout.addWidget(build_box)

        # Log
        log_box = QGroupBox("Log")
        log_layout = QVBoxLayout(log_box)
        self.log_output = QTextEdit()
        self.log_output.setReadOnly(True)
        self.log_output.setFont(QFont("Monospace", 9))
        self.log_output.setMinimumHeight(160)
        self.log_output.setStyleSheet("background:#111; color:#e0e0e0;")
        btn_clear = QPushButton("Clear")
        btn_clear.clicked.connect(self.log_output.clear)
        log_layout.addWidget(self.log_output)
        log_layout.addWidget(btn_clear)
        layout.addWidget(log_box)

        self._build_process = QProcess(self)
        self._build_process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._build_process.readyReadStandardOutput.connect(self._read_build_output)
        self._build_process.finished.connect(self._build_finished)
        self._build_process.errorOccurred.connect(self._build_error)
        self._health = QTimer(self)
        self._health.setInterval(1000)
        self._health.timeout.connect(self._check_capture)
        self._worker = None
        self._running = False
        self._stream_serial = None
        self._verify_timer = QTimer(self)
        self._verify_timer.setSingleShot(True)
        self._verify_timer.setInterval(3000)
        self._verify_timer.timeout.connect(self.verify_device.emit)
        self._missing_refreshes = 0

    def on_devices_updated(self, devices: list):
        self.device_combo.populate(devices)
        if not self._running:
            return
        if any(d["serial"] == self._stream_serial and d["state"] == "device" for d in devices):
            self._verify_timer.stop()
            self._missing_refreshes = 0
        elif not self._verify_timer.isActive():
            self._missing_refreshes += 1
            if self._missing_refreshes == 1:
                self._verify_timer.start()
            else:
                self._log("Phone disconnected from ADB")
                self._stop()

    def _log(self, msg: str):
        self.log_output.append(msg)
        self.log_output.verticalScrollBar().setValue(
            self.log_output.verticalScrollBar().maximum())

    def _toggle(self):
        if self._running:
            self._stop()
        else:
            self._start()

    def _start(self):
        serial = self.device_combo.selected_serial()
        if not serial:
            self._log("⚠ Select a device first")
            return
        w, h = self._resolutions[self.res_combo.currentIndex()]
        fps = int(self.fps_combo.currentText())
        try:
            bitrate = int(self.bitrate_combo.currentText())
            if not 1 <= bitrate <= 2_048_000:
                raise ValueError
        except ValueError:
            self._log("Enter a bitrate from 1 to 2048000 kbps")
            return
        self._log(f"--- Starting {w}x{h} @ {fps}fps {bitrate}kbps on {serial} ---")
        self.btn_toggle.setEnabled(False)
        self._enable_settings(False)
        self._stream_serial = serial
        self._missing_refreshes = 0
        self._worker = SecondScreenWorker(serial, w, h, fps, bitrate)
        self._worker.log_line.connect(self._log)
        self._worker.finished.connect(self._on_started)
        self._worker.start()

    def _on_started(self, ok: bool, msg: str):
        self.btn_toggle.setEnabled(True)
        self._enable_settings(not ok or msg == "NEEDS_INSTALL")
        if not ok:
            self._log(f"❌ Failed: {msg}")
            return
        if msg == "NEEDS_INSTALL":
            self._log("⚠ Droidcast app not installed on phone.")
            self._log("  Click 'Install App on Phone' then 'Start Second Screen' again.")
            secondscreen.stop_second_screen()
            return
        self._running = True
        self.verify_device.emit()
        self._health.start()
        self.btn_toggle.setText("⏹ Stop Second Screen")
        self._log(f"✅ {msg}")
        self._log("Receiver opened. Connection controls hide when the first frame appears.")

    def _enable_settings(self, enabled):
        for widget in (self.res_combo, self.fps_combo, self.bitrate_combo, self.device_combo):
            widget.setEnabled(enabled)

    def _check_capture(self):
        if self._running and not secondscreen.is_running():
            self._log(secondscreen.capture_error() or "Desktop capture ended")
            self._stop()

    def _stop(self):
        self._verify_timer.stop()
        self._health.stop()
        self._enable_settings(True)
        self._log("--- Stopping ---")
        secondscreen.stop_second_screen()
        self._running = False
        self.btn_toggle.setText("▶ Start Second Screen")
        self._log("Stopped.")

    def _install_app(self):
        serial = self.device_combo.selected_serial()
        if not serial:
            self._log("⚠ Select a device first")
            return
        self._log(f"Installing Droidcast app on {serial}…")
        ok, msg = secondscreen.install_app(serial)
        self._log(f"{'✅' if ok else '❌'} {msg}")

    def _build_apk(self):
        android_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "android")
        self._log(f"Building APK in {android_dir}…")
        self.btn_build.setEnabled(False)
        self._build_process.setWorkingDirectory(android_dir)
        self._build_process.start(os.path.join(android_dir, "gradlew"), ["assembleDebug"])

    def _read_build_output(self):
        data = bytes(self._build_process.readAllStandardOutput())
        if data:
            self._log(data.decode(errors="replace").rstrip())

    def _build_finished(self, code, status):
        self.btn_build.setEnabled(True)
        if code == 0 and status == QProcess.ExitStatus.NormalExit:
            self._log("APK built. Click Install App on Phone to update the receiver.")
        else:
            self._log(f"Build failed (exit {code})")

    def _build_error(self, error):
        self._log(self._build_process.errorString())
        if error == QProcess.ProcessError.FailedToStart:
            self.btn_build.setEnabled(True)

    def _quick_launch(self, cmd: list):
        dn = secondscreen.get_display_num()
        if dn is None:
            self._log("⚠ Start second screen first, then launch apps")
            return
        try:
            secondscreen.launch_app_in_display(dn, cmd)
        except OSError as error:
            self._log(str(error))
            return
        self._log(f"Launched: {' '.join(cmd)}")

    def _launch_custom(self):
        cmd_str = self.custom_cmd.text().strip()
        if not cmd_str:
            return
        self._quick_launch(cmd_str.split())

# ── Main Window ──────────────────────────────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Droidcast")
        self.setMinimumSize(860, 600)

        _icon_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "droidcast.png")
        self._app_icon = QIcon(_icon_path) if os.path.exists(_icon_path) else QIcon()
        self.setWindowIcon(self._app_icon)

        self.devices_tab   = DevicesTab()
        self.dashboard_tab = DashboardTab()
        self.profiles_tab  = ProfilesTab()
        self.webcam_tab    = WebcamTab()
        self.recordings_tab = RecordingsTab()
        self.automation_tab = AutomationTab()
        self.secondscreen_tab = SecondScreenTab()

        # Wire device discovery to all tabs that need a device dropdown
        self.secondscreen_tab.verify_device.connect(self.devices_tab.refresh)
        self.devices_tab.devices_updated.connect(self.profiles_tab.on_devices_updated)
        self.devices_tab.devices_updated.connect(self.webcam_tab.on_devices_updated)
        self.devices_tab.devices_updated.connect(self.automation_tab.on_devices_updated)
        self.devices_tab.devices_updated.connect(self.secondscreen_tab.on_devices_updated)
        self.devices_tab.recording_saved.connect(self._notify_recording)

        tabs = QTabWidget()
        tabs.addTab(self.devices_tab,      "📱 Devices")
        tabs.addTab(self.dashboard_tab,    "🖥 Dashboard")
        tabs.addTab(self.profiles_tab,     "⚙ Profiles")
        tabs.addTab(self.webcam_tab,       "📷 Webcam")
        tabs.addTab(self.recordings_tab,   "⏺ Recordings")
        tabs.addTab(self.automation_tab,   "🤖 Automation")
        tabs.addTab(self.secondscreen_tab, "🖥 Second Screen")
        self.setCentralWidget(tabs)

        # ── System tray ───────────────────────────────────────────────────
        self._tray = QSystemTrayIcon(self._app_icon, self)
        tray_menu = QMenu()
        act_show  = QAction("Show", self)
        act_theme = QAction("Switch to Dark Theme", self)
        act_quit  = QAction("Quit", self)
        act_show.triggered.connect(self.show)
        act_theme.triggered.connect(lambda: self._toggle_theme(act_theme))
        act_quit.triggered.connect(QApplication.instance().quit)
        tray_menu.addAction(act_show)
        tray_menu.addAction(act_theme)
        tray_menu.addSeparator()
        tray_menu.addAction(act_quit)
        self._tray.setContextMenu(tray_menu)
        self._tray.activated.connect(
            lambda reason: self.show()
            if reason == QSystemTrayIcon.ActivationReason.Trigger else None
        )
        self._tray.show()
        self._dark_mode = False

        # ── Menu bar theme toggle ─────────────────────────────────────────
        view_menu = self.menuBar().addMenu("View")
        self._theme_action = QAction("Switch to Dark Theme", self)
        self._theme_action.triggered.connect(
            lambda: self._toggle_theme(self._theme_action, act_theme)
        )
        view_menu.addAction(self._theme_action)

    def _toggle_theme(self, *actions):
        self._dark_mode = not self._dark_mode
        app = QApplication.instance()
        if self._dark_mode:
            palette = QPalette()
            palette.setColor(QPalette.ColorRole.Window,          QColor(30, 30, 30))
            palette.setColor(QPalette.ColorRole.WindowText,      QColor(220, 220, 220))
            palette.setColor(QPalette.ColorRole.Base,            QColor(20, 20, 20))
            palette.setColor(QPalette.ColorRole.AlternateBase,   QColor(40, 40, 40))
            palette.setColor(QPalette.ColorRole.Text,            QColor(220, 220, 220))
            palette.setColor(QPalette.ColorRole.Button,          QColor(50, 50, 50))
            palette.setColor(QPalette.ColorRole.ButtonText,      QColor(220, 220, 220))
            palette.setColor(QPalette.ColorRole.Highlight,       QColor(0, 120, 215))
            palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
            app.setPalette(palette)
            label = "Switch to Light Theme"
        else:
            app.setPalette(app.style().standardPalette())
            label = "Switch to Dark Theme"
        for action in actions:
            action.setText(label)

    def _notify_recording(self, path: str):
        if self._tray.isSystemTrayAvailable():
            self._tray.showMessage(
                "Droidcast",
                f"Recording: {os.path.basename(path)}",
                QSystemTrayIcon.MessageIcon.Information,
                3000
            )

    def closeEvent(self, event):
        self.devices_tab.stop_discovery()
        tab = self.secondscreen_tab
        workers = (self.devices_tab._worker, tab._worker)
        if (any(worker and worker.isRunning() for worker in workers) or
                tab._build_process.state() != QProcess.ProcessState.NotRunning):
            event.ignore()
            self.setEnabled(False)
            QTimer.singleShot(150, self.close)
            return
        tab._health.stop()
        secondscreen.stop_second_screen()
        dashboard.stop_all()
        stop_process(self.webcam_tab._proc)
        for proc, _ in self.devices_tab._recordings.values():
            stop_process(proc)
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Droidcast")
    app.setDesktopFileName("droidcast")
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
