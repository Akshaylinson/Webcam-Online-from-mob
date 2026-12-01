import subprocess
from datetime import datetime
from pathlib import Path

ADB = str(Path(__file__).parent.parent / "adb")
SCRCPY = str(Path(__file__).parent.parent / "scrcpy")
SCREENSHOTS_DIR = Path.home() / "scrcpy-screenshots"


def _adb(serial: str, args: list[str], timeout: int = 10) -> tuple[int, str, str]:
    try:
        result = subprocess.run(
            [ADB, "-s", serial] + args,
            capture_output=True, text=True, timeout=timeout
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except subprocess.TimeoutExpired:
        return -1, "", f"adb timed out after {timeout}s"


def screenshot(serial: str) -> str:
    """Take a screenshot and save locally. Returns saved file path."""
    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    local_path = SCREENSHOTS_DIR / f"{serial}_{timestamp}.png"
    device_path = f"/sdcard/scrcpy_shot_{timestamp}.png"
    _adb(serial, ["shell", "screencap", "-p", device_path])
    _adb(serial, ["pull", device_path, str(local_path)])
    _adb(serial, ["shell", "rm", device_path])
    return str(local_path)


def screen_record(serial: str, duration_sec: int = 30) -> subprocess.Popen:
    """
    Record screen via scrcpy (no display). Returns Popen handle.
    Stop by calling proc.terminate().
    """
    from gui.recording import start_recording
    proc, path = start_recording(serial, extra_args=["--no-display"])
    return proc, path


def shell(serial: str, command: str) -> tuple[int, str]:
    """Run an adb shell command. Returns (returncode, output)."""
    code, out, err = _adb(serial, ["shell"] + command.split())
    return code, out or err


def install_apk(serial: str, apk_path: str) -> tuple[int, str]:
    """Install an APK on the device."""
    code, out, err = _adb(serial, ["install", "-r", apk_path], timeout=60)
    return code, out or err


def launch_app(serial: str, package: str, activity: str = None) -> tuple[int, str]:
    """Launch an app by package name."""
    target = f"{package}/{activity}" if activity else package
    return shell(serial, f"am start -n {target}")


def list_packages(serial: str) -> list[str]:
    """Return list of installed package names."""
    _, out = shell(serial, "pm list packages")
    return [line.replace("package:", "").strip() for line in out.splitlines() if line.startswith("package:")]
