"""
secondscreen.py — DroidCast Second Screen

Architecture:
  Mutter RecordVirtual  → creates virtual monitor inside GNOME, no kernel module
  PipeWire node         → GStreamer pipewiresrc → H.264 TCP :9765
  ADB reverse tunnel    → Android app decodes + displays fullscreen
  Touch on phone        → TCP :9766 → Mutter RemoteDesktop pointer injection
"""

import logging, subprocess, threading, socket, time, struct, queue
from pathlib import Path
from gui.processes import stop_process

ADB        = str(Path(__file__).parent.parent / "adb")
APK_PATH   = str(Path(__file__).parent.parent / "android" / "app" / "build" /
               "outputs" / "apk" / "debug" / "app-debug.apk")
PACKAGE    = "com.droidcast.receiver"
VIDEO_PORT = 9765
INPUT_PORT = 9766
IDLE_FRAME_SECONDS = 3
DECODER_DRAIN_SECONDS = 0.15


# ── helpers ───────────────────────────────────────────────────────────────────

def check_dependencies() -> dict[str, bool]:
    try:
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        Gst.init(None)
    except (ImportError, ValueError):
        return {"GStreamer Python bindings": False}
    return {name: Gst.ElementFactory.find(name) is not None
            for name in ("pipewiresrc", "appsrc", "videoconvert", "x264enc", "appsink")}


def _adb(args: list[str], serial: str = "", timeout: int = 15) -> tuple[int, str]:
    cmd = [ADB] + (["-s", serial] if serial else []) + args
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return -1, f"adb timed out after {timeout}s"


# ── ADB tunnel ────────────────────────────────────────────────────────────────

def setup_adb_tunnel(serial: str) -> tuple[bool, str]:
    installed = []
    for port in [VIDEO_PORT, INPUT_PORT]:
        rc, msg = _adb(["reverse", f"tcp:{port}", f"tcp:{port}"], serial)
        if rc != 0:
            for previous in installed:
                _adb(["reverse", "--remove", f"tcp:{previous}"], serial)
            return False, f"adb reverse tcp:{port} failed: {msg}"
        installed.append(port)
    return True, "ADB tunnel ready"


def teardown_adb_tunnel(serial: str):
    for port in [VIDEO_PORT, INPUT_PORT]:
        _adb(["reverse", "--remove", f"tcp:{port}"], serial)


# ── APK management ────────────────────────────────────────────────────────────

def is_app_installed(serial: str) -> bool:
    _, out = _adb(["shell", "pm", "list", "packages", PACKAGE], serial)
    return PACKAGE in out


def install_app(serial: str) -> tuple[bool, str]:
    if not Path(APK_PATH).exists():
        return False, "APK not found — build with: cd android && ./gradlew assembleDebug"
    rc, msg = _adb(["install", "-r", APK_PATH], serial, timeout=60)
    return rc == 0, msg


def launch_app(serial: str, width: int = 1920, height: int = 1080):
    rc, msg = _adb(["shell", "am", "start", "-W", "--activity-single-top",
          "--ei", "width", str(width),
          "--ei", "height", str(height),
          "-n", f"{PACKAGE}/.MainActivity"], serial)
    return rc == 0 and "Error:" not in msg, msg


# ── Mutter ScreenCast: RecordVirtual ─────────────────────────────────────────

class MutterVirtualScreen:
    """Share one Mutter session between the virtual output and absolute input."""

    def __init__(self):
        self._bus = None
        self._remote = None
        self._loop = None
        self._loop_thread = None
        self.node_id = None
        self._stream_path = None
        self._input_queue: queue.Queue = queue.Queue(maxsize=4)
        self._dispatch_thread: threading.Thread | None = None
        self._dispatch_running = False

    def start(self, width: int, height: int) -> tuple[bool, str]:
        self.width, self.height = width, height
        try:
            import dbus
            import dbus.mainloop.glib
            from gi.repository import GLib

            self._bus = dbus.SessionBus(private=True, mainloop=dbus.mainloop.glib.DBusGMainLoop())
            self._loop = GLib.MainLoop()
            self._loop_thread = threading.Thread(target=self._loop.run, daemon=True)
            self._loop_thread.start()

            def interface(name, path, suffix=""):
                return dbus.Interface(self._bus.get_object(name, path), name + suffix)

            rd = "org.gnome.Mutter.RemoteDesktop"
            sc = "org.gnome.Mutter.ScreenCast"
            remote_path = interface(rd, "/org/gnome/Mutter/RemoteDesktop").CreateSession()
            self._remote = interface(rd, remote_path, ".Session")
            session_id = self._remote.Get(rd + ".Session", "SessionId",
                                          dbus_interface=dbus.PROPERTIES_IFACE)
            cast_path = interface(sc, "/org/gnome/Mutter/ScreenCast").CreateSession(
                {"remote-desktop-session-id": session_id})
            cast = interface(sc, cast_path, ".Session")
            self._stream_path = cast.RecordVirtual(
                {"cursor-mode": dbus.UInt32(1), "is-platform": dbus.Boolean(True)})
            ready = threading.Event()

            def node_added(node_id):
                self.node_id = int(node_id)
                ready.set()

            interface(sc, self._stream_path, ".Stream").connect_to_signal(
                "PipeWireStreamAdded", node_added)
            self._remote.Start()
            if not ready.wait(5):
                raise RuntimeError("Timed out waiting for Mutter's PipeWire node")
            self._dispatch_running = True
            self._dispatch_thread = threading.Thread(
                target=self._dispatch_loop, daemon=True, name="droidcast-input-dispatch")
            self._dispatch_thread.start()
            return True, f"Virtual monitor ready — PipeWire node {self.node_id}"
        except Exception as e:
            self.stop()
            return False, f"Could not create the virtual monitor: {e}"

    def _dispatch_loop(self):
        """Handles only press/release events on the GLib thread.
        MOVE is called directly from the receive thread — no timer needed."""
        from gi.repository import GLib

        def _tick():
            if not self._dispatch_running:
                return False
            remote = self._remote
            stream = self._stream_path
            if remote is None or stream is None:
                return True
            while True:
                try:
                    action = self._input_queue.get_nowait()
                except queue.Empty:
                    break
                if action is None:
                    return False
                try:
                    remote.NotifyPointerButton(0x110, action == 1)
                except Exception:
                    pass
            return True

        GLib.timeout_add(8, _tick)

    def move_and_click(self, action: int, x: float, y: float, phone_w: int, phone_h: int):
        if action not in (0, 1, 2) or min(phone_w, phone_h) <= 0:
            return
        ax = max(0, min(self.width - 1, x * self.width / phone_w))
        ay = max(0, min(self.height - 1, y * self.height / phone_h))
        if action == 2:
            # Call directly on this thread — D-Bus round-trip is ~0.17ms,
            # far cheaper than waiting for a GLib timer tick.
            try:
                self._remote.NotifyPointerMotionAbsolute(self._stream_path, ax, ay)
            except Exception:
                pass
        else:
            try:
                self._input_queue.put_nowait(action)
            except queue.Full:
                pass

    def release_button(self):
        try:
            self._input_queue.put_nowait(0)
        except queue.Full:
            pass

    def stop(self):
        self._dispatch_running = False
        try:
            self._input_queue.put_nowait(None)   # wake drain if blocked
        except Exception:
            pass
        if self._dispatch_thread and self._dispatch_thread.is_alive():
            self._dispatch_thread.join(timeout=1)
        try:
            if self._remote:
                self._remote.Stop()
        except Exception:
            pass
        if self._loop:
            self._loop.quit()
        if self._loop_thread:
            self._loop_thread.join(timeout=1)
        if self._bus:
            self._bus.close()
        self._remote = self._bus = None


class H264Server:
    def __init__(self, node_id, fps, bitrate_kbps, out_w, out_h):
        self.node_id = node_id
        self.fps = fps
        self.bitrate_kbps = bitrate_kbps
        self.width, self.height = out_w, out_h
        self._server_sock = None
        self._pipeline = None
        self._clients = {}
        self._latest = None
        self._capture_caps = None
        self._priming = False
        self._settle_until = 0.0
        self._lock = threading.Lock()
        self._running = False
        self.error = None
        self._reader = None
        self._acceptor = None

    def _push_picture(self, gst):
        # Caller holds _lock. Keep the PipeWire buffer alive while the encoder
        # uses its memory. Give a replay a new running timestamp without copying pixels.
        raw = self._latest.get_buffer()
        buf = raw.copy_region(gst.BufferCopyFlags.MEMORY | gst.BufferCopyFlags.META,
                              0, raw.get_size())
        buf.add_parent_buffer_meta(raw)
        buf.duration = gst.SECOND // self.fps
        return self._source.emit("push-buffer", buf)

    def _capture_picture(self, sink, gst):
        sample = sink.emit("pull-sample")
        if sample is None:
            return gst.FlowReturn.EOS
        with self._lock:
            caps = sample.get_caps()
            if self._capture_caps != caps:
                self._capture_caps = caps
                # Variable capture cadence, fixed codec timing. This lets the
                # codec emit the first picture without waiting for a second one.
                raw_format = caps.get_structure(0).copy()
                raw_format.remove_field("framerate")
                raw_format.remove_field("max-framerate")
                timing = gst.Caps.new_empty()
                timing.append_structure(raw_format)
                rate = gst.Caps.from_string(f"video/x-raw,framerate={self.fps}/1")
                self._source.set_property("caps", timing.intersect(rate))
            self._latest = sample
            if self._priming or self._clients:
                self._settle_until = time.monotonic() + DECODER_DRAIN_SECONDS
                return self._push_picture(gst)
        return gst.FlowReturn.OK

    def _start_encoder(self, gst):
        for encoder in ("vah264lpenc", "vah264enc", "x264enc"):
            hardware = encoder != "x264enc"
            if hardware and (not gst.ElementFactory.find(encoder) or
                             not gst.ElementFactory.find("h264parse")):
                continue
            fmt = "NV12" if hardware else "I420"
            if hardware:
                options = "target-usage=7 ref-frames=1 b-frames=0 cabac=false dct8x8=false rate-control=cbr"
            else:
                options = "speed-preset=ultrafast tune=zerolatency"
            # Repeat SPS/PPS on hardware IDRs so a viewer can join midstream.
            parser = "! h264parse config-interval=-1 " if hardware else ""
            pipeline = None
            try:
                pipeline = gst.parse_launch(
                    f"pipewiresrc path={self.node_id} do-timestamp=true keepalive-time=0 "
                    f"! video/x-raw,width={self.width},height={self.height},framerate=0/1,"
                    f"max-framerate={self.fps}/1 "
                    "! appsink name=capture emit-signals=true sync=false async=false enable-last-sample=false "
                    "appsrc name=pictures is-live=true format=time do-timestamp=true "
                    "max-buffers=1 max-bytes=0 leaky-type=downstream "
                    f"! videoconvert ! video/x-raw,format={fmt} ! {encoder} name=encoder "
                    f"bitrate={self.bitrate_kbps} key-int-max={self.fps} {options} "
                    f"{parser}! video/x-h264,profile=(string){{baseline,constrained-baseline}},"
                    "stream-format=byte-stream,alignment=au "
                    "! appsink name=video sync=false max-buffers=2")
                self._capture_caps = None
                self._source = pipeline.get_by_name("pictures")
                capture = pipeline.get_by_name("capture")
                capture.connect("new-sample", self._capture_picture, gst)
                capture.connect("eos", lambda _, source: source.emit("end-of-stream"), self._source)
                self._priming = True
                pipeline.set_state(gst.State.PLAYING)
                sink = pipeline.get_by_name("video")
                if sink.emit("try-pull-sample", 5 * gst.SECOND) is None:
                    error = pipeline.get_bus().pop_filtered(gst.MessageType.ERROR)
                    raise RuntimeError(error.parse_error()[0].message if error else
                                       "Timed out waiting for the first virtual monitor frame")
                self._priming = False
                self._pipeline = pipeline
                self.encoder_name = encoder
                return sink
            except Exception as error:
                if pipeline is not None:
                    pipeline.set_state(gst.State.NULL)
                self._latest = self._source = None
                self._priming = False
                if not hardware:
                    raise
                logging.warning("Could not start %s: %s. Trying next encoder.", encoder, error)

    def start(self) -> tuple[bool, str]:
        try:
            import gi
            gi.require_version("Gst", "1.0")
            from gi.repository import Gst
            Gst.init(None)
            self._server_sock = socket.create_server(("127.0.0.1", VIDEO_PORT))
            self._server_sock.settimeout(0.5)
            sink = self._start_encoder(Gst)
            self._running = True
            self._acceptor = threading.Thread(target=self._accept_loop, args=(Gst,), daemon=True)
            self._reader = threading.Thread(target=self._read_gst, args=(sink, Gst), daemon=True)
            self._acceptor.start()
            self._reader.start()
            return True, "Capturing the virtual monitor"
        except Exception as e:
            self.stop()
            return False, f"Could not start screen capture: {e}"

    def _accept_loop(self, gst):
        while self._running:
            try:
                conn, _ = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            conn.settimeout(1)
            with self._lock:
                if not self._running:
                    conn.close()
                    break
                self._clients[conn] = False  # wait for a keyframe with SPS/PPS
            request = gst.Structure.new_from_string(
                "GstForceKeyUnit, running-time=(guint64)18446744073709551615, "
                "all-headers=(boolean)true, count=(uint)0")
            self._pipeline.get_by_name("encoder").get_static_pad("src").send_event(
                gst.Event.new_custom(gst.EventType.CUSTOM_UPSTREAM, request))
            with self._lock:
                if self._latest is not None:
                    self._settle_until = time.monotonic() + DECODER_DRAIN_SECONDS
                    self._push_picture(gst)

    def _read_gst(self, sink, gst):
        while self._running:
            # Some Android decoders buffer a few pictures. Flush the last visual
            # change through those decoders before switching to sparse keepalives.
            settling = time.monotonic() < self._settle_until
            timeout = IDLE_FRAME_SECONDS * gst.SECOND
            if settling:
                timeout = max(gst.SECOND // self.fps, 30 * gst.MSECOND)
            sample = sink.emit("try-pull-sample", timeout)
            if sample is None:
                if not self._running:
                    break
                msg = self._pipeline.get_bus().pop_filtered(gst.MessageType.ERROR)
                if sink.get_property("eos") or msg:
                    self.error = msg.parse_error()[0].message if msg else "Desktop capture ended"
                    break
                # Existing receivers expect video within ten seconds. A sparse
                # key/P frame also detects dead peers on a completely still desktop.
                with self._lock:
                    if self._clients and self._latest is not None:
                        self._push_picture(gst)
                continue
            buf = sample.get_buffer()
            keyframe = not buf.has_flags(gst.BufferFlags.DELTA_UNIT)
            with self._lock:
                clients = list(self._clients.items())
            packet = None
            for conn, started in clients:
                if not started and not keyframe:
                    continue
                if packet is None:
                    size = buf.get_size()
                    packet = struct.pack(">I", size) + buf.extract_dup(0, size)
                try:
                    conn.sendall(packet)
                    if not started:
                        with self._lock:
                            if conn in self._clients:
                                self._clients[conn] = True
                except OSError:
                    with self._lock:
                        self._clients.pop(conn, None)
                    conn.close()
        self._running = False
        self._close_clients()

    def _close_clients(self):
        with self._lock:
            for conn in self._clients:
                conn.close()
            self._clients.clear()

    def stop(self):
        self._running = False
        if self._server_sock:
            self._server_sock.close()
        self._close_clients()
        if self._pipeline:
            from gi.repository import Gst
            self._pipeline.set_state(Gst.State.NULL)
        if self._acceptor:
            self._acceptor.join()
        if self._reader:
            self._reader.join()
        self._close_clients()
        self._pipeline = None
        self._source = self._latest = None


# ── Touch input receiver ──────────────────────────────────────────────────────

class InputReceiver:
    def __init__(self, remote_desktop: MutterVirtualScreen):
        self._thread = None
        self._rd = remote_desktop
        self._server_sock: socket.socket | None = None
        self._running = False

    def start(self) -> tuple[bool, str]:
        try:
            self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._server_sock.bind(("127.0.0.1", INPUT_PORT))
            self._server_sock.listen(1)
            self._server_sock.settimeout(0.5)
        except OSError as e:
            if self._server_sock:
                self._server_sock.close()
            return False, f"Cannot bind input port: {e}"
        self._running = True
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        return True, f"Input receiver on port {INPUT_PORT}"

    def _accept_loop(self):
        while self._running:
            try:
                conn, _ = self._server_sock.accept()
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self._handle(conn)
            except socket.timeout:
                continue
            except Exception:
                break

    def _handle(self, conn: socket.socket):
        pressed = False
        try:
            conn.settimeout(0.05)
            buf = b""
            while self._running:
                try:
                    data = conn.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    action, x, y, pw, ph = line.split(b",")
                    action = int(action)
                    self._rd.move_and_click(action, float(x), float(y), int(pw), int(ph))
                    if action in (0, 1):
                        pressed = action == 1
                if len(buf) > 256:
                    break
        except Exception:
            logging.exception("Phone pointer input interrupted")
        finally:
            conn.close()
            if pressed:
                self._rd.release_button()

    def stop(self):
        self._running = False
        if self._server_sock:
            try: self._server_sock.close()
            except Exception: pass

        if self._thread:
            self._thread.join()


# ── App launcher ──────────────────────────────────────────────────────────────

_app_procs: list[subprocess.Popen] = []


def launch_app_in_display(_unused: int, cmd: list[str]) -> subprocess.Popen:
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _app_procs.append(proc)
    return proc


def stop_apps():
    global _app_procs
    for p in _app_procs:
        stop_process(p)
    _app_procs.clear()


# ── Public API ────────────────────────────────────────────────────────────────

_server: H264Server | None = None
_input_rx: InputReceiver | None = None
_virtual_screen: MutterVirtualScreen | None = None
_active_serial: str = ""


def start_second_screen(
    serial: str,
    width: int = 1920,
    height: int = 1080,
    fps: int = 60,
    bitrate_kbps: int = 8000,
) -> tuple[bool, str]:
    global _server, _input_rx, _virtual_screen, _active_serial

    if min(width, height, fps, bitrate_kbps) <= 0 or bitrate_kbps > 2_048_000:
        return False, "Enter a positive resolution, frame rate and valid x264 bitrate"
    stop_second_screen()

    if not is_app_installed(serial):
        return True, "NEEDS_INSTALL"

    _virtual_screen = MutterVirtualScreen()
    ok, msg = _virtual_screen.start(width, height)
    if not ok:
        _virtual_screen = None
        return False, msg
    node_id = _virtual_screen.node_id

    _server = H264Server(node_id, fps=fps, bitrate_kbps=bitrate_kbps,
                         out_w=width, out_h=height)
    ok, msg = _server.start()
    if not ok:
        stop_second_screen()
        return False, msg

    _input_rx = InputReceiver(_virtual_screen)
    ok, msg = _input_rx.start()
    if not ok:
        stop_second_screen()
        return False, msg

    ok, msg = setup_adb_tunnel(serial)
    if not ok:
        stop_second_screen()
        return False, msg
    _active_serial = serial

    ok, msg = launch_app(serial, width=width, height=height)
    if not ok:
        stop_second_screen()
        return False, f"Could not open receiver: {msg}"

    return True, (
        f"✅ Virtual monitor ready ({width}x{height}, {_server.encoder_name}) — "
        f"drag any window onto it. Phone shows that monitor."
    )


def stop_second_screen():
    global _server, _input_rx, _virtual_screen, _active_serial
    stop_apps()
    if _server:
        _server.stop()
        _server = None
    if _input_rx:
        _input_rx.stop()
        _input_rx = None
    if _virtual_screen:
        _virtual_screen.stop()
        _virtual_screen = None
    if _active_serial:
        teardown_adb_tunnel(_active_serial)
        _active_serial = ""
    time.sleep(0.2)


def capture_error() -> str | None:
    return _server.error if _server else None


def is_running() -> bool:
    return _server is not None and _server._running


def get_display_num() -> int | None:
    return 0 if is_running() else None


def get_displays() -> list[dict]:
    return []
