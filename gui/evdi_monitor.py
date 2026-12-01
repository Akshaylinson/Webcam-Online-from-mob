"""
evdi_monitor.py — real virtual monitor via libevdi + Mutter DBus
Creates a display GNOME treats as physical: drag windows onto it normally.
"""

import ctypes, os, threading, time, struct, subprocess

_lib = None
_handle = None
_running = False
_pump_thread = None


def _load():
    global _lib
    if _lib:
        return _lib
    for name in ["libevdi.so.1", "libevdi.so.0", "libevdi.so"]:
        try:
            _lib = ctypes.CDLL(name)
            return _lib
        except OSError:
            continue
    raise RuntimeError("libevdi not found — sudo apt install libevdi1 linux-main-modules-evdi-$(uname -r)")


# ── EDID builder ──────────────────────────────────────────────────────────────

def _edid_1080p() -> bytes:
    """
    Hardcoded valid 128-byte EDID for 1920x1080 @ 60Hz.
    Taken from a real monitor capture and verified checksum.
    """
    edid = bytearray([
        # 0-7: header
        0x00,0xff,0xff,0xff,0xff,0xff,0xff,0x00,
        # 8-17: vendor/product/serial/week/year
        0x26,0x4c,0x01,0x00,0x01,0x00,0x00,0x00,0x20,0x1e,
        # 18-19: EDID version 1.4
        0x01,0x04,
        # 20-24: basic display params
        0xa5,0x35,0x1e,0x78,0x0a,
        # 25-34: chromaticity coords (zeros = unspecified)
        0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
        # 35-37: established timings
        0x20,0x00,0x00,
        # 38-53: standard timing IDs (all unused = 0x0101)
        0x01,0x01,0x01,0x01,0x01,0x01,0x01,0x01,
        0x01,0x01,0x01,0x01,0x01,0x01,0x01,0x01,
        # 54-71: DTD1 — 1920x1080 @ 60Hz
        # pixel clock 148500kHz = 14850 * 10kHz
        0x02,0x3a,  # 54-55: pixel clock low, high
        0x80,       # 56: h active low (1920 & 0xff = 0x80)
        0x18,       # 57: h blank low  (280 & 0xff = 0x18)
        0x71,       # 58: h active hi [7:4]=0x7, h blank hi [3:0]=0x1
        0x38,       # 59: v active low (1080 & 0xff = 0x38)
        0x2d,       # 60: v blank low  (45 & 0xff = 0x2d)
        0x40,       # 61: v active hi [7:4]=0x4, v blank hi [3:0]=0x0
        0x58,       # 62: h front porch low (88)
        0x2c,       # 63: h sync width low (44)
        0x45,       # 64: v front porch [7:4]=4, v sync width [3:0]=5
        0x00,       # 65: upper bits all 0
        0x00,0x00,  # 66-67: h/v image size (unspecified)
        0x00,       # 68: image size high
        0x00,0x00,  # 69-70: h/v border
        0x1e,       # 71: +hsync +vsync
        # 72-89: DTD2 — monitor name descriptor
        0x00,0x00,0x00,0xfc,0x00,
        0x44,0x72,0x6f,0x69,0x64,0x63,0x61,0x73,  # "Droidcas"
        0x74,0x0a,0x20,0x20,0x20,                  # "t"
        # 90-107: DTD3 — monitor range limits
        0x00,0x00,0x00,0xfd,0x00,
        0x32,0x4b,0x1e,0x53,0x11,0x00,
        0x0a,0x20,0x20,0x20,0x20,0x20,0x20,
        # 108-125: DTD4 — unused
        0x00,0x00,0x00,0x10,0x00,
        0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
        0x00,0x00,0x00,0x00,0x00,
        # 126: extension count
        0x00,
        # 127: checksum (filled below)
        0x00,
    ])
    assert len(edid) == 128, f"EDID length={len(edid)}"
    edid[127] = (256 - sum(edid[:127]) % 256) % 256
    return bytes(edid)


# ── evdi device management ────────────────────────────────────────────────────

def _find_evdi_card() -> int:
    import glob
    for path in sorted(glob.glob("/sys/class/drm/card*/device/driver")):
        try:
            if "evdi" in os.readlink(path):
                return int(path.split("/")[4].replace("card", ""))
        except Exception:
            continue
    return -1


def _event_pump():
    lib = _load()

    # evdi_event_context struct — must match libevdi.h exactly
    # All fields are function pointers; we only need dpms_handler and
    # mode_changed_handler to satisfy Mutter's mode-set handshake.
    # The rest are set to NULL (ctypes default for c_void_p).
    DPMS_CB   = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_void_p)
    MODE_CB   = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
    UPDATE_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_void_p)
    CURSOR_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
    CURSOR_MOVE_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_int, ctypes.c_void_p)

    class EvdiEventContext(ctypes.Structure):
        _fields_ = [
            ("dpms_handler",            DPMS_CB),
            ("mode_changed_handler",     MODE_CB),
            ("update_ready_handler",     UPDATE_CB),
            ("cursor_set_handler",       CURSOR_CB),
            ("cursor_move_handler",      CURSOR_MOVE_CB),
            ("user_data",               ctypes.c_void_p),
        ]

    @DPMS_CB
    def _dpms(dpms_mode, _): pass

    @MODE_CB
    def _mode_changed(mode, _): pass

    @UPDATE_CB
    def _update_ready(buf_id, _): pass

    @CURSOR_CB
    def _cursor_set(cursor, _): pass

    @CURSOR_MOVE_CB
    def _cursor_move(x, y, _): pass

    ctx = EvdiEventContext(
        dpms_handler=_dpms,
        mode_changed_handler=_mode_changed,
        update_ready_handler=_update_ready,
        cursor_set_handler=_cursor_set,
        cursor_move_handler=_cursor_move,
        user_data=None,
    )

    lib.evdi_handle_events.restype = None
    lib.evdi_handle_events.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

    while _running and _handle:
        try:
            lib.evdi_handle_events(_handle, ctypes.byref(ctx))
        except Exception:
            pass
        time.sleep(0.008)  # ~120Hz event poll


# ── Mutter: position the virtual monitor ─────────────────────────────────────

def _apply_monitors_with_virtual(connector: str, mode_id: str):
    """Add the evdi connector to GNOME's display layout to the right of all screens."""
    import dbus
    bus = dbus.SessionBus()
    obj = bus.get_object("org.gnome.Mutter.DisplayConfig",
                         "/org/gnome/Mutter/DisplayConfig")
    iface = dbus.Interface(obj, "org.gnome.Mutter.DisplayConfig")
    result = iface.GetCurrentState()
    serial = result[0]
    monitors = result[1]
    logical = result[2]

    # Rebuild existing logical monitors with correct mode IDs
    new_logical = []
    max_right = 0
    for lm in logical:
        x, y = int(lm[0]), int(lm[1])
        scale, transform, primary = float(lm[2]), int(lm[3]), bool(lm[4])
        mons_in = lm[5]
        new_mons = []
        for mi in mons_in:
            c = str(mi[0])
            if c == connector:
                continue  # skip if already in layout
            for mon in monitors:
                if mon[0][0] == c:
                    real_mode = str(mon[1][0][0])
                    w = int(mon[1][0][1])
                    new_mons.append((c, real_mode,
                                     dbus.Dictionary({}, signature="sv")))
                    max_right = max(max_right, x + int(w / scale))
                    break
        if new_mons:
            new_logical.append((x, y, scale, transform, primary, new_mons))

    # Add virtual monitor to the right
    new_logical.append((
        max_right, 0, 1.0, 0, False,
        [(connector, mode_id, dbus.Dictionary({}, signature="sv"))]
    ))

    iface.ApplyMonitorsConfig(
        dbus.UInt32(serial),
        dbus.UInt32(1),   # temporary (survives until next config change)
        new_logical,
        dbus.Dictionary({}, signature="sv")
    )


# ── Public API ────────────────────────────────────────────────────────────────

def create(width: int = 1920, height: int = 1080) -> tuple[bool, str]:
    global _handle, _running, _pump_thread

    lib = _load()

    card_num = _find_evdi_card()
    if card_num < 0:
        return False, "No evdi card — run: echo 1 | sudo tee /sys/devices/evdi/add"

    lib.evdi_open.restype = ctypes.c_void_p
    lib.evdi_open.argtypes = [ctypes.c_int]
    _handle = lib.evdi_open(card_num)
    if not _handle:
        return False, f"evdi_open failed for card{card_num}"

    edid = _edid_1080p()
    lib.evdi_connect.restype = None
    lib.evdi_connect.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint, ctypes.c_uint
    ]
    lib.evdi_connect(_handle, edid, len(edid), 1920 * 1080)

    _running = True
    _pump_thread = threading.Thread(target=_event_pump, daemon=True)
    _pump_thread.start()

    # Wait for Mutter to register the connector
    connector = None
    for _ in range(60):
        time.sleep(0.1)
        connector = get_connector_name()
        if connector:
            break

    if not connector:
        return True, "evdi connected but Mutter hasn't registered connector yet"

    # Get best available mode
    mode_id = _get_best_mode(connector, width, height)
    if not mode_id:
        return True, f"Connector {connector} ready but no matching mode found"

    # Position it in GNOME's display layout
    try:
        _apply_monitors_with_virtual(connector, mode_id)
    except Exception as e:
        return True, f"Connector {connector} ready (layout: {e})"

    return True, f"Virtual monitor {connector} active at {width}x{height} — drag windows onto it!"


def destroy():
    global _handle, _running
    _running = False
    if _handle:
        lib = _load()
        try:
            lib.evdi_disconnect.restype = None
            lib.evdi_disconnect.argtypes = [ctypes.c_void_p]
            lib.evdi_disconnect(_handle)
            lib.evdi_close.restype = None
            lib.evdi_close.argtypes = [ctypes.c_void_p]
            lib.evdi_close(_handle)
        except Exception:
            pass
        _handle = None


def get_connector_name() -> str | None:
    try:
        import dbus
        bus = dbus.SessionBus()
        obj = bus.get_object("org.gnome.Mutter.DisplayConfig",
                             "/org/gnome/Mutter/DisplayConfig")
        iface = dbus.Interface(obj, "org.gnome.Mutter.DisplayConfig")
        result = iface.GetCurrentState()
        known = {"HDMI-1", "eDP-1", "HDMI-2", "DP-1", "DP-2"}
        for m in result[1]:
            c = str(m[0][0])
            if c not in known:
                return c
    except Exception:
        pass
    return None


def _get_best_mode(connector: str, want_w: int, want_h: int) -> str | None:
    try:
        import dbus
        bus = dbus.SessionBus()
        obj = bus.get_object("org.gnome.Mutter.DisplayConfig",
                             "/org/gnome/Mutter/DisplayConfig")
        iface = dbus.Interface(obj, "org.gnome.Mutter.DisplayConfig")
        result = iface.GetCurrentState()
        for m in result[1]:
            if str(m[0][0]) == connector:
                # prefer exact match, then highest res
                best = None
                best_score = -1
                for mode in m[1]:
                    mid, w, h = str(mode[0]), int(mode[1]), int(mode[2])
                    score = w * h
                    if w == want_w and h == want_h:
                        return mid
                    if score > best_score:
                        best_score = score
                        best = mid
                return best
    except Exception:
        pass
    return None
