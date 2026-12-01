import subprocess
import re
from pathlib import Path

ADB = str(Path(__file__).parent.parent / "adb")


def _run(args: list[str]) -> str:
    try:
        result = subprocess.run([ADB] + args, capture_output=True, text=True, timeout=5)
        return result.stdout.strip()
    except Exception:
        return ""


def list_devices() -> list[dict]:
    """Return connected devices as list of {serial, state, model}."""
    output = _run(["devices", "-l"])
    devices = []
    for line in output.splitlines()[1:]:
        line = line.strip()
        if not line or "offline" in line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial = parts[0]
        state = parts[1]
        model = ""
        for part in parts[2:]:
            if part.startswith("model:"):
                model = part.split(":", 1)[1].replace("_", " ")
        devices.append({"serial": serial, "state": state, "model": model or serial})
    return devices


def connect_wifi(ip: str, port: int = 5555) -> tuple[bool, str]:
    """Connect to a device over WiFi. Returns (success, message)."""
    output = _run(["connect", f"{ip}:{port}"])
    success = "connected" in output.lower() and "unable" not in output.lower()
    return success, output


def disconnect(serial: str) -> str:
    return _run(["disconnect", serial])


def scan_wifi_range(base_ip: str, port: int = 5555) -> list[str]:
    """Scan a /24 subnet for ADB devices. Returns list of reachable serials."""
    import concurrent.futures

    prefix = ".".join(base_ip.split(".")[:3])
    found = []

    def try_connect(i):
        ip = f"{prefix}.{i}"
        ok, msg = connect_wifi(ip, port)
        if ok:
            return f"{ip}:{port}"
        return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        results = ex.map(try_connect, range(1, 255))
    found = [r for r in results if r]
    return found
