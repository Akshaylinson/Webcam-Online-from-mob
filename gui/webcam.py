import subprocess
from pathlib import Path

SCRCPY = str(Path(__file__).parent.parent / "scrcpy")


def list_v4l2_devices() -> list[str]:
    """Return available /dev/videoX devices."""
    return sorted(str(p) for p in Path("/dev").glob("video*"))


def list_cameras(serial: str) -> str:
    """Run --list-cameras and return raw output."""
    try:
        result = subprocess.run(
            [SCRCPY, "--serial", serial, "--list-cameras"],
            capture_output=True, text=True, timeout=8
        )
        return (result.stdout + result.stderr).strip()
    except Exception as e:
        return str(e)


def list_camera_sizes(serial: str, camera_id: str) -> str:
    """Run --list-camera-sizes for a specific camera ID."""
    try:
        result = subprocess.run(
            [SCRCPY, "--serial", serial,
             "--list-camera-sizes", f"--camera-id={camera_id}"],
            capture_output=True, text=True, timeout=8
        )
        return (result.stdout + result.stderr).strip()
    except Exception as e:
        return str(e)


def start_webcam(serial: str, v4l2_sink: str = "/dev/video0",
                 camera: str = "back", camera_id: str = "",
                 codec: str = "h264", max_size: str = "1280",
                 bitrate: str = "2M") -> subprocess.Popen:
    """
    Stream phone camera to a v4l2 sink.
    Requires v4l2loopback kernel module: sudo modprobe v4l2loopback
    """
    cmd = [SCRCPY, "--serial", serial, "--video-source=camera",
           f"--v4l2-sink={v4l2_sink}", "--no-audio"]

    # camera selection: prefer explicit ID over facing
    if camera_id:
        cmd += [f"--camera-id={camera_id}"]
    else:
        cmd += [f"--camera-facing={camera}"]

    if codec:
        cmd += [f"--video-codec={codec}"]
    if max_size:
        cmd += ["--max-size", max_size]
    if bitrate:
        cmd += ["--video-bit-rate", bitrate]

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
