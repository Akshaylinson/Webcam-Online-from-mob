import subprocess
from pathlib import Path

SCRCPY = str(Path(__file__).parent.parent / "scrcpy")


def list_v4l2_devices() -> list[str]:
    """Return available /dev/videoX devices."""
    return sorted(str(p) for p in Path("/dev").glob("video*"))


def start_webcam(serial: str, v4l2_sink: str = "/dev/video0",
                 camera: str = "back") -> subprocess.Popen:
    """
    Stream phone camera to a v4l2 sink.
    camera: 'back' or 'front'
    Requires v4l2loopback kernel module: sudo modprobe v4l2loopback
    """
    cmd = [
        SCRCPY,
        "--serial", serial,
        "--video-source=camera",
        f"--camera-facing={camera}",
        f"--v4l2-sink={v4l2_sink}",
        "--no-playback",
    ]
    return subprocess.Popen(cmd)


def ensure_v4l2loopback() -> tuple[bool, str]:
    """Load v4l2loopback module if not loaded. Returns (success, message)."""
    try:
        result = subprocess.run(
            ["lsmod"], capture_output=True, text=True
        )
        if "v4l2loopback" in result.stdout:
            return True, "v4l2loopback already loaded"
        subprocess.run(
            ["sudo", "modprobe", "v4l2loopback"], check=True
        )
        return True, "v4l2loopback loaded"
    except subprocess.CalledProcessError as e:
        return False, f"Failed to load v4l2loopback: {e}"
