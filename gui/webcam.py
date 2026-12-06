import subprocess
from pathlib import Path

SCRCPY = str(Path(__file__).parent.parent / "scrcpy")
ADB    = str(Path(__file__).parent.parent / "adb")


def toggle_torch(serial: str, on: bool) -> tuple[bool, str]:
    """Turn the camera torch on or off via ADB."""
    value = "1" if on else "0"
    try:
        result = subprocess.run(
            [ADB, "-s", serial, "shell",
             f"settings put system screen_brightness {value}; "
             f"cmd camera set-torch-mode 0 {value}"],
            capture_output=True, text=True, timeout=5
        )
        return result.returncode == 0, (result.stdout + result.stderr).strip()
    except Exception as e:
        return False, str(e)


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
             "--video-source=camera", "--list-camera-sizes", f"--camera-id={camera_id}"],
            capture_output=True, text=True, timeout=8
        )
        return (result.stdout + result.stderr).strip()
    except Exception as e:
        return str(e)


def start_webcam(serial: str, v4l2_sink: str = "/dev/video0",
                 camera: str = "back", camera_id: str = "",
                 codec: str = "h264", max_size: str = "1280",
                 bitrate: str = "2M",
                 preview: bool = False) -> subprocess.Popen:
    """
    Stream phone camera to a v4l2 sink.
    Requires v4l2loopback kernel module: sudo modprobe v4l2loopback
    """
    cmd = [SCRCPY, "--serial", serial, "--video-source=camera",
           f"--v4l2-sink={v4l2_sink}", "--no-audio"]

    if not preview:
        # --no-window kills the video pipeline (implies --no-video-playback)
        # which stops frames reaching the v4l2 sink entirely.
        # Move the window off-screen instead — pipeline stays alive, no visible window.
        cmd += ["--window-x=-10000", "--window-y=-10000",
                "--window-width=1", "--window-height=1",
                "--window-borderless"]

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


V4L2_NR = 10          # use /dev/video10 to avoid clashing with real webcams
V4L2_LABEL = "Mobile Camera"


def ensure_v4l2loopback(reload: bool = False) -> tuple[bool, str]:
    """Load (or reload) v4l2loopback with exclusive_caps=1 so Chrome/Meet sees it."""
    try:
        result = subprocess.run(["lsmod"], capture_output=True, text=True, timeout=5)
        loaded = "v4l2loopback" in result.stdout
        if loaded and not reload:
            caps = Path("/sys/module/v4l2loopback/parameters/exclusive_caps").read_text().strip()
            if caps.split(",")[0].upper() == "Y":
                return True, f"v4l2loopback already loaded (/dev/video{V4L2_NR})"
            reload = True

        if loaded and reload:
            subprocess.run(["sudo", "modprobe", "-r", "v4l2loopback"],
                           check=True, timeout=15)

        subprocess.run(
            ["sudo", "modprobe", "v4l2loopback",
             f"video_nr={V4L2_NR}",
             f"card_label={V4L2_LABEL}",
             "exclusive_caps=1"],
            check=True, timeout=15
        )
        return True, f"v4l2loopback loaded → /dev/video{V4L2_NR} (exclusive_caps=1)"
    except subprocess.TimeoutExpired:
        return False, "modprobe timed out — try running manually: sudo modprobe v4l2loopback"
    except subprocess.CalledProcessError as e:
        return False, f"Failed to load v4l2loopback: {e}"
