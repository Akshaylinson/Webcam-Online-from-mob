import subprocess
import os
from datetime import datetime
from pathlib import Path

SCRCPY = str(Path(__file__).parent.parent / "scrcpy")
RECORDINGS_DIR = Path.home() / "scrcpy-recordings"


def recordings_dir() -> Path:
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    return RECORDINGS_DIR


def start_recording(serial: str, extra_args: list[str] = None) -> tuple[subprocess.Popen, str]:
    """Start a scrcpy session with recording. Returns the Popen handle."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    filename = recordings_dir() / f"{serial}_{timestamp}.mp4"
    cmd = [SCRCPY, "--serial", serial, "--record", str(filename)]
    if extra_args:
        cmd += extra_args
    proc = subprocess.Popen(cmd)
    return proc, str(filename)


def start_scheduled_recording(serial: str, duration_sec: int) -> tuple[subprocess.Popen, str]:
    """Record for a fixed duration (--time-limit). Returns (proc, path)."""
    if duration_sec <= 0:
        raise ValueError("Duration must be positive")
    return start_recording(serial, extra_args=[f"--time-limit={duration_sec}"])


def list_recordings() -> list[dict]:
    """Return all recordings with metadata."""
    files = sorted(recordings_dir().glob("*.mp4"), key=os.path.getmtime, reverse=True)
    result = []
    for f in files:
        stat = f.stat()
        result.append({
            "path": str(f),
            "name": f.name,
            "size_mb": round(stat.st_size / 1_000_000, 2),
            "created": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        })
    return result
