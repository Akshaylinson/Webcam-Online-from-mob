import sys
import os
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QListWidget, QListWidgetItem, QTabWidget,
    QLineEdit, QFormLayout, QSpinBox, QCheckBox, QComboBox,
    QTextEdit, QGroupBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QFileDialog
)
from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt6.QtGui import QFont, QColor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gui.discovery import list_devices, connect_wifi, disconnect
from gui.profiles import get_profile, save_profile, all_profiles, delete_profile
from gui import dashboard, recording, webcam, automation


# ── Shared device list (refreshed every 3s, broadcast to all tabs) ───────────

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

    def selected_serial(self) -> str:
        return self.currentData() or ""


# ── Devices Tab ──────────────────────────────────────────────────────────────

class DevicesTab(QWidget):
    devices_updated = pyqtSignal(list)   # broadcast to other tabs

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)

        # WiFi connect bar
        wifi_box = QGroupBox("Connect via WiFi")
        wifi_layout = QHBoxLayout(wifi_box)
        self.ip_input = QLineEdit()
        self.ip_input.setPlaceholderText("192.168.1.x")
        self.port_input = QLineEdit("5555")
        self.port_input.setFixedWidth(60)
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
        self.btn_disconnect = QPushButton("✕ Disconnect")

        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_mirror.clicked.connect(self._toggle_mirror)
        self.btn_record.clicked.connect(self._toggle_record)
        self.btn_disconnect.clicked.connect(self._disconnect)

        for b in [self.btn_refresh, self.btn_mirror, self.btn_record, self.btn_disconnect]:
            btn_row.addWidget(b)
        layout.addLayout(btn_row)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        # active recording handles: {serial: (Popen, path)}
        self._recordings: dict[str, tuple] = {}
        self._mirroring: set[str] = set()

        self._timer = QTimer()
        self._timer.timeout.connect(self.refresh)
        self._timer.start(3000)
        self.refresh()

    def refresh(self):
        self._worker = DiscoveryWorker()
        self._worker.devices_found.connect(self._populate)
        self._worker.start()

    def _populate(self, devices: list):
        self.device_list.clear()
        for d in devices:
            label = f"{d['model']}  [{d['serial']}]  {d['state']}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, d["serial"])
            if d["state"] == "device":
                item.setForeground(QColor("#2ecc71"))
            self.device_list.addItem(item)
        self.status_label.setText(f"{len(devices)} device(s) found")
        self.devices_updated.emit(devices)

    def _selected_serial(self) -> str | None:
        item = self.device_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _connect_wifi(self):
        ip = self.ip_input.text().strip()
        port = int(self.port_input.text().strip() or "5555")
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
        port = int(self.port_input.text().strip() or "5555")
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
        if serial in self._mirroring:
            dashboard.stop(serial)
            self._mirroring.discard(serial)
            self.btn_mirror.setText("▶ Launch Mirror")
            self.status_label.setText(f"Mirror stopped for {serial}")
        else:
            dashboard.launch(serial)
            self._mirroring.add(serial)
            self.btn_mirror.setText("⏹ Stop Mirror")
            self.status_label.setText(f"Mirror launched for {serial}")

    def _toggle_record(self):
        serial = self._selected_serial()
        if not serial:
            self.status_label.setText("Select a device first")
            return
        if serial in self._recordings:
            proc, path = self._recordings.pop(serial)
            if proc.poll() is None:
                proc.terminate()
            self.btn_record.setText("⏺ Record Session")
            self.status_label.setText(f"Recording saved: {path}")
        else:
            proc, path = recording.start_recording(serial)
            self._recordings[serial] = (proc, path)
            self.btn_record.setText("⏹ Stop Recording")
            self.status_label.setText(f"Recording → {path}")

    def _disconnect(self):
        serial = self._selected_serial()
        if not serial:
            self.status_label.setText("Select a device first")
            return
        disconnect(serial)
        self.status_label.setText(f"Disconnected {serial}")
        self.refresh()


# ── Dashboard Tab ────────────────────────────────────────────────────────────

class DashboardTab(QWidget):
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

        self._timer = QTimer()
        self._timer.timeout.connect(self.refresh)
        self._timer.start(2000)
        self.refresh()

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

        form.addRow("Device:", self.device_combo)
        form.addRow("v4l2 Sink:", self.v4l2_combo)
        form.addRow("Camera Facing:", self.camera_combo)
        form.addRow("Camera ID (override):", self.camera_id_input)
        form.addRow("Video Codec:", self.codec_combo)
        form.addRow("Max Size (px):", self.size_combo)
        form.addRow("Bitrate:", self.bitrate_combo)
        form.addRow("Webcam Preview:", self.preview_combo)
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
            self._proc.terminate()
            self._proc = None
            self.btn_webcam.setText("▶ Start Webcam")
            self.status.setText("Webcam stopped")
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
        self.status.setText(
            f"Streaming → {self.v4l2_combo.currentText()}  "
            f"[codec={self.codec_combo.currentText()} "
            f"size={self.size_combo.currentText()} "
            f"bitrate={self.bitrate_combo.currentText()}]"
        )

    def _stop(self):
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            self.status.setText("Webcam stopped")
        else:
            self.status.setText("No active webcam stream")


# ── Recordings Tab ───────────────────────────────────────────────────────────

class RecordingsTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel(f"Saved recordings in: {recording.RECORDINGS_DIR}"))

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["File", "Size (MB)", "Created"])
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

        # Auto-refresh every 5s so new recordings appear
        self._timer = QTimer()
        self._timer.timeout.connect(self.refresh)
        self._timer.start(5000)
        self.refresh()

    def refresh(self):
        recs = recording.list_recordings()
        self.table.setRowCount(len(recs))
        for row, r in enumerate(recs):
            self.table.setItem(row, 0, QTableWidgetItem(r["name"]))
            self.table.setItem(row, 1, QTableWidgetItem(str(r["size_mb"])))
            self.table.setItem(row, 2, QTableWidgetItem(r["created"]))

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
        path = automation.screenshot(s)
        self._log(f"✅ Screenshot saved: {path}")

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


# ── Main Window ──────────────────────────────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Droidcast")
        self.setMinimumSize(860, 600)

        _icon_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "droidcast.png")
        if os.path.exists(_icon_path):
            from PyQt6.QtGui import QIcon
            self.setWindowIcon(QIcon(_icon_path))

        self.devices_tab   = DevicesTab()
        self.dashboard_tab = DashboardTab()
        self.profiles_tab  = ProfilesTab()
        self.webcam_tab    = WebcamTab()
        self.recordings_tab = RecordingsTab()
        self.automation_tab = AutomationTab()

        # Wire device discovery to all tabs that need a device dropdown
        self.devices_tab.devices_updated.connect(self.profiles_tab.on_devices_updated)
        self.devices_tab.devices_updated.connect(self.webcam_tab.on_devices_updated)
        self.devices_tab.devices_updated.connect(self.automation_tab.on_devices_updated)

        tabs = QTabWidget()
        tabs.addTab(self.devices_tab,    "📱 Devices")
        tabs.addTab(self.dashboard_tab,  "🖥 Dashboard")
        tabs.addTab(self.profiles_tab,   "⚙ Profiles")
        tabs.addTab(self.webcam_tab,     "📷 Webcam")
        tabs.addTab(self.recordings_tab, "⏺ Recordings")
        tabs.addTab(self.automation_tab, "🤖 Automation")
        self.setCentralWidget(tabs)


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
