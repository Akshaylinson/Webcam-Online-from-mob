"""
secondscreen.py — Phone as a second/third/fourth monitor for DroidCast

How it works:
  1. Detect session type (X11 / Wayland)
  2. On X11: use xrandr to add a virtual monitor positioned next to existing displays
     On Wayland/GNOME: use Xvfb on a side display + XWayland bridge (best effort)
  3. ffmpeg captures that virtual display region and streams MJPEG over HTTP
  4. Phone opens http://<host-ip>:<port> in Chrome full-screen → sees the monitor
  5. Mouse events on the phone side are NOT needed — the mouse crosses over
     naturally because Linux sees it as a real monitor in the layout

Requirements (auto-checked):
  X11 path  : xrandr, ffmpeg, xdotool, xf86-video-dummy (or Xvfb)
  Wayland   : Xvfb + ffmpeg (partial — no native mouse crossover)
"""

import subprocess
import threading
import socket
import os
import re
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

# ── helpers ──────────────────────────────────────────────────────────────────

def get_session_type() -> str:
    return os.environ.get("XDG_SESSION_TYPE", "unknown").lower()


def get_lan_ip() -> str:
    try:
        result = subprocess.run(
            ["ip", "route", "get", "1.1.1.1"],
            capture_output=True, text=True, timeout=3
        )
        m = re.search(r"src (\d+\.\d+\.\d+\.\d+)", result.stdout)
        return m.group(1) if m else "127.0.0.1"
    except Exception:
        return "127.0.0.1"


def get_connected_displays() -> list[dict]:
    """Return list of {name, w, h, x, y} for each connected display."""
    try:
        out = subprocess.run(["xrandr"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    displays = []
    for line in out.splitlines():
        m = re.match(r"(\S+) connected.*?(\d+)x(\d+)\+(\d+)\+(\d+)", line)
        if m:
            displays.append({
                "name": m.group(1),
                "w": int(m.group(2)), "h": int(m.group(3)),
                "x": int(m.group(4)), "y": int(m.group(5)),
            })
    return displays


def _rightmost_x(displays: list[dict]) -> int:
    if not displays:
        return 1920
    return max(d["x"] + d["w"] for d in displays)


def check_dependencies() -> dict[str, bool]:
    def has(cmd): return subprocess.run(
        ["which", cmd], capture_output=True).returncode == 0
    return {
        "ffmpeg":   has("ffmpeg"),
        "xrandr":   has("xrandr"),
        "Xvfb":     has("Xvfb"),
        "xdotool":  has("xdotool"),
    }


# ── virtual display ───────────────────────────────────────────────────────────

class VirtualDisplay:
    """
    Creates a virtual framebuffer (Xvfb) and, on X11, adds it to the
    display layout via xrandr so the mouse can cross into it.
    """

    def __init__(self, width: int, height: int, position: str = "right"):
        self.width = width
        self.height = height
        self.position = position          # right | left | above | below
        self.display_num = 99             # :99
        self.display_name = "VIRTUAL1"
        self._xvfb_proc: subprocess.Popen | None = None
        self.active = False
        self._x_offset = 0
        self._y_offset = 0

    def start(self) -> tuple[bool, str]:
        session = get_session_type()

        if session == "x11":
            return self._start_x11()
        else:
            # Wayland: start Xvfb on :99, stream from it
            # No native mouse crossover — but stream works
            return self._start_xvfb_only()

    def _start_x11(self) -> tuple[bool, str]:
        """
        X11 path: add a dummy output via xrandr so GNOME/X11 sees a real
        second monitor. Mouse crosses over natively.
        """
        displays = get_connected_displays()
        if not displays:
            return False, "No displays detected via xrandr"

        # Calculate position for the new virtual display
        if self.position == "right":
            self._x_offset = _rightmost_x(displays)
            self._y_offset = 0
        elif self.position == "left":
            self._x_offset = -self.width
            self._y_offset = 0
        elif self.position == "above":
            self._x_offset = 0
            self._y_offset = -self.height
        else:  # below
            self._x_offset = 0
            self._y_offset = max(d["y"] + d["h"] for d in displays)

        mode_name = f"DROIDCAST_{self.width}x{self.height}"

        # Create modeline
        try:
            cvt = subprocess.run(
                ["cvt", str(self.width), str(self.height), "60"],
                capture_output=True, text=True, timeout=5
            )
            modeline = re.search(r"Modeline\s+(.+)", cvt.stdout)
            if not modeline:
                return False, "cvt failed to generate modeline"
            mode_args = modeline.group(1).strip().split()
            mode_name_cvt = mode_args[0].strip('"')

            subprocess.run(["xrandr", "--newmode"] + mode_args, capture_output=True)
            subprocess.run(
                ["xrandr", "--addmode", "VIRTUAL1", mode_name_cvt],
                capture_output=True
            )
            subprocess.run([
                "xrandr", "--output", "VIRTUAL1", "--mode", mode_name_cvt,
                "--pos", f"{self._x_offset}x{self._y_offset}"
            ], check=True, capture_output=True)

            self.active = True
            return True, (
                f"Virtual monitor added at position {self._x_offset},{self._y_offset} "
                f"({self.width}x{self.height}) — move your mouse to the "
                f"{'right' if self.position == 'right' else self.position} edge to cross over"
            )
        except subprocess.CalledProcessError as e:
            # VIRTUAL1 not available — fall back to Xvfb
            return self._start_xvfb_only()

    def _find_free_display(self) -> int:
        """Find a display number that has no lock file and no running Xvfb."""
        for n in range(10, 100):
            lock = Path(f"/tmp/.X{n}-lock")
            if not lock.exists():
                return n
            # Lock exists — check if the PID inside is still alive
            try:
                pid = int(lock.read_text().strip())
                os.kill(pid, 0)   # raises if dead
            except (ValueError, ProcessLookupError, PermissionError):
                # Stale lock — remove it
                try:
                    lock.unlink()
                    sock = Path(f"/tmp/.X11-unix/X{n}")
                    if sock.exists():
                        sock.unlink()
                    return n
                except Exception:
                    continue
        return 50  # fallback

    def _start_xvfb_only(self) -> tuple[bool, str]:
        """
        Wayland / fallback path: Xvfb virtual framebuffer.
        Stream works, but mouse does NOT cross over natively.
        """
        try:
            self.display_num = self._find_free_display()
            self._xvfb_proc = subprocess.Popen(
                ["Xvfb", f":{self.display_num}",
                 "-screen", "0", f"{self.width}x{self.height}x24",
                 "-ac"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE
            )
            # Wait up to 3s for Xvfb to be ready
            for _ in range(30):
                time.sleep(0.1)
                if self._xvfb_proc.poll() is not None:
                    err = self._xvfb_proc.stderr.read().decode(errors="replace").strip()
                    return False, f"Xvfb failed to start (display :{self.display_num}): {err}"
                if Path(f"/tmp/.X11-unix/X{self.display_num}").exists():
                    break  # socket is up — ready

            if self._xvfb_proc.poll() is not None:
                err = self._xvfb_proc.stderr.read().decode(errors="replace").strip()
                return False, f"Xvfb exited: {err}"

            self._x_offset = 0
            self._y_offset = 0
            self.active = True
            return True, (
                f"Virtual framebuffer started at :{self.display_num} "
                f"({self.width}x{self.height}). "
                "Note: on Wayland, mouse does not cross over automatically. "
                "Open the stream URL on your phone to see this display."
            )
        except FileNotFoundError:
            return False, "Xvfb not installed. Run: sudo apt install xvfb"

    def stop(self):
        if self._xvfb_proc and self._xvfb_proc.poll() is None:
            self._xvfb_proc.terminate()
        # Remove xrandr virtual output if on X11
        if get_session_type() == "x11":
            subprocess.run(
                ["xrandr", "--output", "VIRTUAL1", "--off"],
                capture_output=True
            )
        self.active = False

    @property
    def capture_display(self) -> str:
        """The display+offset string for ffmpeg -i argument."""
        if get_session_type() == "x11":
            return f":0+{self._x_offset},{self._y_offset}"
        return f":{self.display_num}+0,0"

    @property
    def capture_size(self) -> str:
        return f"{self.width}x{self.height}"


# ── MJPEG HTTP stream ─────────────────────────────────────────────────────────

class MJPEGStream:
    """
    Captures a display region with ffmpeg and serves it as MJPEG over HTTP.
    Phone opens http://<ip>:<port> in Chrome — no app needed.
    """

    def __init__(self, virtual_display: VirtualDisplay, port: int = 8080,
                 fps: int = 30, quality: int = 5):
        self.vd = virtual_display
        self.port = port
        self.fps = fps
        self.quality = quality          # ffmpeg qscale: 2=best, 31=worst
        self._ffmpeg_proc: subprocess.Popen | None = None
        self._server: HTTPServer | None = None
        self._server_thread: threading.Thread | None = None
        self._frame_lock = threading.Lock()
        self._latest_frame: bytes = b""
        self._running = False

    def start(self) -> tuple[bool, str]:
        if not self.vd.active:
            return False, "Virtual display not started"

        # Start ffmpeg → pipe raw MJPEG frames
        env = os.environ.copy()
        env["DISPLAY"] = f":{self.vd.display_num}" if get_session_type() != "x11" else ":0"

        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "x11grab",
            "-r", str(self.fps),
            "-s", self.vd.capture_size,
            "-i", self.vd.capture_display,
            "-vf", f"scale={self.vd.width}:{self.vd.height}",
            "-vcodec", "mjpeg",
            "-q:v", str(self.quality),
            "-f", "mjpeg",
            "pipe:1"
        ]

        try:
            self._ffmpeg_proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env
            )
        except FileNotFoundError:
            return False, "ffmpeg not found. Run: sudo apt install ffmpeg"

        self._running = True

        # Thread to read ffmpeg frames
        threading.Thread(target=self._read_frames, daemon=True).start()

        # Start HTTP server
        stream = self

        class ReuseHTTPServer(HTTPServer):
            allow_reuse_address = True

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a): pass  # silence access logs

            def do_GET(self):
                if self.path == "/stream":
                    self.send_response(200)
                    self.send_header("Content-Type",
                                     "multipart/x-mixed-replace; boundary=frame")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    try:
                        while stream._running:
                            with stream._frame_lock:
                                frame = stream._latest_frame
                            if frame:
                                self.wfile.write(
                                    b"--frame\r\n"
                                    b"Content-Type: image/jpeg\r\n\r\n"
                                    + frame + b"\r\n"
                                )
                            time.sleep(1 / stream.fps)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                else:
                    # Root page — auto-opens the stream full screen
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    html = f"""<!DOCTYPE html>
<html>
<head>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>DroidCast Second Screen</title>
  <style>
    * {{ margin:0; padding:0; background:#000; }}
    body {{ display:flex; justify-content:center; align-items:center;
            width:100vw; height:100vh; overflow:hidden; }}
    img  {{ width:100vw; height:100vh; object-fit:contain; }}
  </style>
</head>
<body>
  <img src="/stream" />
  <script>
    // Keep screen awake
    if ('wakeLock' in navigator) navigator.wakeLock.request('screen');
    // Full screen on tap
    document.body.addEventListener('click', () => {{
      if (document.fullscreenElement) document.exitFullscreen();
      else document.documentElement.requestFullscreen();
    }});
  </script>
</body>
</html>"""
                    self.wfile.write(html.encode())

        try:
            self._server = ReuseHTTPServer(("0.0.0.0", self.port), Handler)
            self._server_thread = threading.Thread(
                target=self._server.serve_forever, daemon=True
            )
            self._server_thread.start()
        except OSError as e:
            return False, f"Could not start HTTP server on port {self.port}: {e}"

        ip = get_lan_ip()
        return True, f"http://{ip}:{self.port}"

    def _read_frames(self):
        """Read MJPEG frames from ffmpeg stdout."""
        buf = b""
        while self._running and self._ffmpeg_proc:
            chunk = self._ffmpeg_proc.stdout.read(65536)
            if not chunk:
                break
            buf += chunk
            # Find complete JPEG frames (SOI=FFD8, EOI=FFD9)
            while True:
                start = buf.find(b"\xff\xd8")
                end   = buf.find(b"\xff\xd9", start + 2)
                if start == -1 or end == -1:
                    break
                frame = buf[start:end + 2]
                with self._frame_lock:
                    self._latest_frame = frame
                buf = buf[end + 2:]

    def stop(self):
        self._running = False
        if self._ffmpeg_proc and self._ffmpeg_proc.poll() is None:
            self._ffmpeg_proc.terminate()
            self._ffmpeg_proc = None
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


# ── window manager + app launcher ────────────────────────────────────────────

_wm_proc: subprocess.Popen | None = None
_app_procs: list[subprocess.Popen] = []


def _display_env(display_num: int) -> dict:
    env = os.environ.copy()
    env["DISPLAY"] = f":{display_num}"
    return env


def start_window_manager(display_num: int) -> tuple[bool, str]:
    """Start openbox (or fallback) inside the virtual display."""
    global _wm_proc
    # Try openbox first, then fluxbox, then twm
    for wm in ["openbox", "fluxbox", "twm", "fvwm"]:
        if subprocess.run(["which", wm], capture_output=True).returncode == 0:
            _wm_proc = subprocess.Popen(
                [wm], env=_display_env(display_num),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            time.sleep(0.5)
            if _wm_proc.poll() is None:
                return True, f"{wm} started on :{display_num}"
    return False, "No window manager found. Run: sudo apt install openbox"


def launch_app_in_display(display_num: int, cmd: list[str]) -> subprocess.Popen:
    """Launch any app inside the virtual display."""
    proc = subprocess.Popen(
        cmd, env=_display_env(display_num),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    _app_procs.append(proc)
    return proc


def set_background(display_num: int, color: str = "#1a1a2e"):
    """Fill the virtual display background with a solid color using xdotool/xsetroot."""
    env = _display_env(display_num)
    subprocess.run(["xsetroot", "-solid", color], env=env,
                   capture_output=True)


def stop_apps():
    global _wm_proc, _app_procs
    for p in _app_procs:
        if p.poll() is None:
            p.terminate()
    _app_procs.clear()
    if _wm_proc and _wm_proc.poll() is None:
        _wm_proc.terminate()
    _wm_proc = None


# ── public API used by the GUI tab ───────────────────────────────────────────

_vd: VirtualDisplay | None = None
_stream: MJPEGStream | None = None


def start_second_screen(
    width: int = 1080,
    height: int = 1920,
    position: str = "right",
    port: int = 8080,
    fps: int = 30,
) -> tuple[bool, str]:
    global _vd, _stream

    stop_second_screen()

    _vd = VirtualDisplay(width, height, position)
    ok, msg = _vd.start()
    if not ok:
        return False, msg

    # Start window manager so apps have a desktop to live in
    wm_ok, wm_msg = start_window_manager(_vd.display_num)
    set_background(_vd.display_num)

    _stream = MJPEGStream(_vd, port=port, fps=fps)
    ok, url_or_err = _stream.start()
    if not ok:
        _vd.stop()
        return False, url_or_err

    return True, url_or_err


def stop_second_screen():
    global _vd, _stream
    stop_apps()
    if _stream:
        _stream.stop()
        _stream = None
        time.sleep(0.5)  # allow OS to release the port
    if _vd:
        _vd.stop()
        _vd = None


def is_running() -> bool:
    return _stream is not None and _stream._running


def get_display_num() -> int | None:
    return _vd.display_num if _vd and _vd.active else None


def get_displays() -> list[dict]:
    return get_connected_displays()
