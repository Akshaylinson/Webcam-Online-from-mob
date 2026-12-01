import sys
import os
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QListWidget, QListWidgetItem, QTabWidget,
    QLineEdit, QFormLayout, QSpinBox, QCheckBox, QComboBox,
    QMessageBox, QFileDialog, QTextEdit, QGroupBox, QTableWidget,
    QTableWidgetItem, QHeaderView
)
from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt6.QtGui import QFont, QColor

# Ensure parent dir is on path when running directly
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gui.discovery import list_devices, connect_wifi, disconnect
from gui.profiles import get_profile, save_profile, all_profiles
from gui import dashboard, recording, webcam, automation


# ── Background worker for device discovery ──────────────────────────────────

class DiscoveryWorker(QThread):
    devices_found = pyqtSignal(list)

    def run(self):
        self.devices_found.emit(list_devices())


# ── Devices Tab ──────────────────────────────────────────────────────────────

class DevicesTab(QWidget):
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
        wifi_layout.addWidget(QLabel("IP:"))
        wifi_layout.addWidget(self.ip_input)
        wifi_layout.addWidget(QLabel("Port:"))
        wifi_layout.addWidget(self.port_input)
        wifi_layout.addWidget(btn_wifi)
        layout.addWidget(wifi_box)

        # Device list
        self.device_list = QListWidget()
        self.device_list.setMinimumHeight(150)
        layout.addWidget(QLabel("Connected Devices:"))
        layout.addWidget(self.device_list)

        # Action buttons
        btn_row = QHBoxLayout()
        self.btn_refresh = QPushButton("⟳ Refresh")
        self.btn_launch = QPushButton("▶ Launch Mirror")
        self.btn_record = QPushButton("⏺ Record Session")
        self.btn_disconnect = QPushButton("✕ Disconnect")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_launch.clicked.connect(self._launch)
        self.btn_record.clicked.connect(self._record)
        self.btn_disconnect.clicked.connect(self._disconnect)
        for b in [self.btn_refresh, self.btn_launch, self.btn_record, self.btn_disconnect]:
            btn_row.addWidget(b)
        layout.addLayout(btn_row)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        # Auto-refresh every 3s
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

    def _launch(self):
        serial = self._selected_serial()
        if not serial:
            return
        dashboard.launch(serial)
        self.status_label.setText(f"Launched mirror for {serial}")

    def _record(self):
        serial = self._selected_serial()
        if not serial:
            return
        proc, path = recording.start_recording(serial)
        self.status_label.setText(f"Recording → {path}")

    def _disconnect(self):
        serial = self._selected_serial()
        if not serial:
            return
        disconnect(serial)
        self.refresh()


# ── Dashboard Tab ────────────────────────────────────────────────────────────

class DashboardTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Active Sessions"))

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Serial", "Status", "Action"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)

        btn_row = QHBoxLayout()
        btn_refresh = QPushButton("⟳ Refresh")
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
            status = "running" if proc.poll() is None else "stopped"
            self.table.setItem(row, 1, QTableWidgetItem(status))
            btn = QPushButton("Stop")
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

        # Left: profile list
        left = QVBoxLayout()
        self.profile_list = QListWidget()
        self.profile_list.currentTextChanged.connect(self._load_profile)
        left.addWidget(QLabel("Saved Profiles"))
        left.addWidget(self.profile_list)
        btn_del = QPushButton("Delete")
        btn_del.clicked.connect(self._delete)
        left.addWidget(btn_del)
        layout.addLayout(left)

        # Right: settings form
        right = QVBoxLayout()
        form = QFormLayout()
        self.serial_input = QLineEdit()
        self.serial_input.setPlaceholderText("device serial or IP:port")
        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(1, 120)
        self.fps_spin.setValue(60)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(0, 4096)
        self.size_spin.setValue(0)
        self.size_spin.setSpecialValueText("No limit")
        self.bitrate_input = QLineEdit("8M")
        self.stay_awake = QCheckBox()
        form.addRow("Serial / IP:", self.serial_input)
        form.addRow("Max FPS:", self.fps_spin)
        form.addRow("Max Size (px):", self.size_spin)
        form.addRow("Bitrate:", self.bitrate_input)
        form.addRow("Stay Awake:", self.stay_awake)
        right.addLayout(form)
        btn_save = QPushButton("Save Profile")
        btn_save.clicked.connect(self._save)
        right.addWidget(btn_save)
        layout.addLayout(right)

        self._refresh_list()

    def _refresh_list(self):
        self.profile_list.clear()
        for serial in all_profiles():
            self.profile_list.addItem(serial)

    def _load_profile(self, serial: str):
        if not serial:
            return
        p = get_profile(serial)
        self.serial_input.setText(serial)
        self.fps_spin.setValue(p.get("max_fps", 60))
        self.size_spin.setValue(p.get("max_size", 0))
        self.bitrate_input.setText(p.get("bitrate", "8M"))
        self.stay_awake.setChecked(p.get("stay_awake", False))

    def _save(self):
        serial = self.serial_input.text().strip()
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
        from gui.profiles import delete_profile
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
        self.serial_input = QLineEdit()
        self.serial_input.setPlaceholderText("device serial")
        self.v4l2_combo = QComboBox()
        self.v4l2_combo.addItems(webcam.list_v4l2_devices() or ["/dev/video0"])
        self.camera_combo = QComboBox()
        self.camera_combo.addItems(["back", "front"])
        form.addRow("Device Serial:", self.serial_input)
        form.addRow("v4l2 Sink:", self.v4l2_combo)
        form.addRow("Camera:", self.camera_combo)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_load = QPushButton("Load v4l2loopback")
        btn_start = QPushButton("▶ Start Webcam")
        btn_stop = QPushButton("⏹ Stop Webcam")
        btn_load.clicked.connect(self._load_module)
        btn_start.clicked.connect(self._start)
        btn_stop.clicked.connect(self._stop)
        btn_row.addWidget(btn_load)
        btn_row.addWidget(btn_start)
        btn_row.addWidget(btn_stop)
        layout.addLayout(btn_row)

        self.status = QLabel("")
        layout.addWidget(self.status)
        self._proc = None

    def _load_module(self):
        ok, msg = webcam.ensure_v4l2loopback()
        self.status.setText(msg)
        self.v4l2_combo.clear()
        self.v4l2_combo.addItems(webcam.list_v4l2_devices() or ["/dev/video0"])

    def _start(self):
        serial = self.serial_input.text().strip()
        if not serial:
            self.status.setText("Enter a device serial first")
            return
        self._proc = webcam.start_webcam(
            serial,
            v4l2_sink=self.v4l2_combo.currentText(),
            camera=self.camera_combo.currentText(),
        )
        self.status.setText(f"Streaming to {self.v4l2_combo.currentText()}")

    def _stop(self):
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            self.status.setText("Webcam stopped")


# ── Recordings Tab ───────────────────────────────────────────────────────────

class RecordingsTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["File", "Size (MB)", "Created"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)

        btn_refresh = QPushButton("⟳ Refresh")
        btn_refresh.clicked.connect(self.refresh)
        layout.addWidget(btn_refresh)
        self.refresh()

    def refresh(self):
        recs = recording.list_recordings()
        self.table.setRowCount(len(recs))
        for row, r in enumerate(recs):
            self.table.setItem(row, 0, QTableWidgetItem(r["name"]))
            self.table.setItem(row, 1, QTableWidgetItem(str(r["size_mb"])))
            self.table.setItem(row, 2, QTableWidgetItem(r["created"]))


# ── Automation Tab ───────────────────────────────────────────────────────────

class AutomationTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.serial_input = QLineEdit()
        self.serial_input.setPlaceholderText("device serial")
        self.shell_input = QLineEdit()
        self.shell_input.setPlaceholderText("adb shell command")
        self.apk_input = QLineEdit()
        self.apk_input.setPlaceholderText("/path/to/app.apk")
        form.addRow("Device Serial:", self.serial_input)
        form.addRow("Shell Command:", self.shell_input)
        form.addRow("APK Path:", self.apk_input)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_screenshot = QPushButton("📷 Screenshot")
        btn_shell = QPushButton("▶ Run Shell")
        btn_install = QPushButton("📦 Install APK")
        btn_packages = QPushButton("📋 List Packages")
        btn_screenshot.clicked.connect(self._screenshot)
        btn_shell.clicked.connect(self._shell)
        btn_install.clicked.connect(self._install)
        btn_packages.clicked.connect(self._packages)
        for b in [btn_screenshot, btn_shell, btn_install, btn_packages]:
            btn_row.addWidget(b)
        layout.addLayout(btn_row)

        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(QFont("Monospace", 9))
        layout.addWidget(self.output)

    def _serial(self) -> str:
        return self.serial_input.text().strip()

    def _log(self, text: str):
        self.output.append(text)

    def _screenshot(self):
        s = self._serial()
        if not s:
            return
        path = automation.screenshot(s)
        self._log(f"Screenshot saved: {path}")

    def _shell(self):
        s = self._serial()
        cmd = self.shell_input.text().strip()
        if not s or not cmd:
            return
        code, out = automation.shell(s, cmd)
        self._log(f"$ {cmd}\n{out}\n[exit {code}]")

    def _install(self):
        s = self._serial()
        apk = self.apk_input.text().strip()
        if not s or not apk:
            return
        code, out = automation.install_apk(s, apk)
        self._log(f"Install: {out} [exit {code}]")

    def _packages(self):
        s = self._serial()
        if not s:
            return
        pkgs = automation.list_packages(s)
        self._log("\n".join(pkgs) if pkgs else "No packages found")


# ── Main Window ──────────────────────────────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("scrcpy Product Layer")
        self.setMinimumSize(800, 560)

        tabs = QTabWidget()
        tabs.addTab(DevicesTab(), "📱 Devices")
        tabs.addTab(DashboardTab(), "🖥 Dashboard")
        tabs.addTab(ProfilesTab(), "⚙ Profiles")
        tabs.addTab(WebcamTab(), "📷 Webcam")
        tabs.addTab(RecordingsTab(), "⏺ Recordings")
        tabs.addTab(AutomationTab(), "🤖 Automation")
        self.setCentralWidget(tabs)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
