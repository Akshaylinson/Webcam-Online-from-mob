import subprocess
from pathlib import Path
from gui.processes import stop_process
from gui.profiles import get_profile

SCRCPY = str(Path(__file__).parent.parent / "scrcpy")

# Active sessions: {serial: Popen}
_sessions: dict[str, subprocess.Popen] = {}


def launch(serial: str, extra_args: list[str] = None) -> subprocess.Popen:
    """Launch a scrcpy window for a device. Loads saved profile args."""
    if serial in _sessions and _sessions[serial].poll() is None:
        return _sessions[serial]  # already running

    profile = get_profile(serial)
    cmd = [SCRCPY, "--serial", serial]

    if profile.get("max_fps"):
        cmd += ["--max-fps", str(profile["max_fps"])]
    if profile.get("max_size"):
        cmd += ["--max-size", str(profile["max_size"])]
    if profile.get("bitrate"):
        cmd += ["--video-bit-rate", str(profile["bitrate"])]
    if profile.get("stay_awake"):
        cmd += ["--stay-awake"]
    if extra_args:
        cmd += extra_args

    proc = subprocess.Popen(cmd)
    _sessions[serial] = proc
    return proc


def stop(serial: str):
    """Terminate a running session."""
    proc = _sessions.get(serial)
    stop_process(proc)
    _sessions.pop(serial, None)


def stop_all():
    for serial in list(_sessions):
        stop(serial)


def active_sessions() -> dict[str, subprocess.Popen]:
    """Return only sessions that are still running."""
    return {s: p for s, p in _sessions.items() if p.poll() is None}


def session_status(serial: str) -> str:
    proc = _sessions.get(serial)
    if proc is None:
        return "not started"
    return "running" if proc.poll() is None else "stopped"
