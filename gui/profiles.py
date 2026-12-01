import json
from pathlib import Path

PROFILES_FILE = Path.home() / ".config" / "scrcpy-product" / "profiles.json"


def _load() -> dict:
    if PROFILES_FILE.exists():
        return json.loads(PROFILES_FILE.read_text())
    return {}


def _save(data: dict):
    PROFILES_FILE.parent.mkdir(parents=True, exist_ok=True)
    PROFILES_FILE.write_text(json.dumps(data, indent=2))


def get_profile(serial: str) -> dict:
    return _load().get(serial, {})


def save_profile(serial: str, settings: dict):
    data = _load()
    data[serial] = settings
    _save(data)


def delete_profile(serial: str):
    data = _load()
    data.pop(serial, None)
    _save(data)


def all_profiles() -> dict:
    return _load()
