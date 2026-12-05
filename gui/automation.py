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
    result = subprocess.run([ADB, "-s", serial, "exec-out", "screencap", "-p"],
                            capture_output=True, timeout=15)
    if result.returncode or not result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError(result.stderr.decode(errors="replace").strip() or "Screenshot failed")
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    local_path = SCREENSHOTS_DIR / f"{serial}_{timestamp}.png"
    local_path.write_bytes(result.stdout)
    return str(local_path)


def screen_record(serial: str, duration_sec: int = 30) -> tuple[subprocess.Popen, str]:
    """Record for the requested duration and return the process and output path."""
    from gui.recording import start_recording
    if duration_sec <= 0:
        raise ValueError("Recording duration must be positive")
    return start_recording(serial, extra_args=["--no-playback", f"--time-limit={duration_sec}"])


def shell(serial: str, command: str) -> tuple[int, str]:
    """Run an adb shell command. Returns (returncode, output)."""
    code, out, err = _adb(serial, ["shell", command])
    return code, out or err


def install_apk(serial: str, apk_path: str) -> tuple[int, str]:
    """Install an APK on the device."""
    code, out, err = _adb(serial, ["install", "-r", apk_path], timeout=60)
    return code, out or err


def launch_app(serial: str, package: str, activity: str = None) -> tuple[int, str]:
    """Launch an app by package name."""
    args = ["am", "start", "-n", f"{package}/{activity}"] if activity else [
        "am", "start", "-a", "android.intent.action.MAIN", "-c",
        "android.intent.category.LAUNCHER", "-p", package]
    code, out, err = _adb(serial, ["shell", *args])
    return code, out or err


def list_packages(serial: str) -> list[str]:
    """Return list of installed package names."""
    _, out = shell(serial, "pm list packages")
    return [line.replace("package:", "").strip() for line in out.splitlines() if line.startswith("package:")]
