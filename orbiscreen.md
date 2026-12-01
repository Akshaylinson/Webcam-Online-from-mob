OrbiScreen turns an Android phone/tablet into a second monitor for a Linux desktop. Video streams one way (Linux → Android), input returns the other way (Android → Linux).

Full Feature List
Display/Capture

Creates a true virtual display (not just a mirror) on supported compositors

KWin virtual output (KDE Plasma 6+)

wlroots headless output (Sway, Hyprland via socket IPC)

XDG Desktop Portal ScreenCast Virtual (GNOME 46+, KDE Plasma 6+)

EVDI kernel module (X11, COSMIC, legacy Wayland)

Fallback: mirror primary display via portal or X11 GetImage

Encoding

H.264 via GStreamer with hardware acceleration: NVENC (Nvidia), VA-API (Intel/AMD), x264 software fallback

CBR 8 Mbps, no B-frames, one-frame VBV buffer

Periodic IDR every 120 frames + on-demand IDR on packet loss

Optional infinite GOP with intra-refresh (ORBISCREEN_INFINITE_GOP=1)

Transport (Linux → Android)

UDP Annex-B with Reed-Solomon FEC (Wi-Fi primary path)

WebTransport/QUIC Annex-B (browser client)

USB AOA (Android Open Accessory) bulk transfer — no adb required

HTTP MPEG-TS fallback (GET /stream)

mDNS/NSD discovery (LAN auto-discovery)

Per-client virtual output (one Virtual-Orbi-<key> output per device on KWin)

Reverse Input (Android → Linux)

Touch, multi-touch, stylus (pressure, tilt, hover), pointer, scroll wheel, keyboard

Injection via: uinput, XTEST (X11), wlroots virtual-pointer/keyboard protocols, XDG RemoteDesktop portal

Coordinate scaling with boundary clamping to virtual display geometry

Security

32-byte random session token per startup

TLS for HTTPS listener (10-year cert, SHA-256 pinned by Android)

WebTransport cert (14-day, hash-pinned, auto-renewed)

Token auth on /stream, /input, /api/control; /health and /api/info open

All secrets stored 0o600, parent dirs 0o700

Host Control Actions (from Android)

Lock screen, blank/unblank display, Ctrl+Alt+Del injection

Desktop GUI (Qt 6 Widgets)

Start/stop/restart daemon via systemd

Set resolution, show QR code for pairing

Connect, Display & Input, Doctor pages

System tray support

EN/AR i18n with RTL layout switching

Android App (Kotlin + Jetpack Compose)

mDNS discovery + /24 subnet scanner

USB accessory auto-detection and AOA handshake

UDP + USB + ExoPlayer player paths

Stream stats overlay (glass-to-glass delay, frame age, rates)

Material 3 theming (Catppuccin Mocha/Latte)

Wi-Fi auto-recovery with cert re-verification

In-app update manager

Web Client (vanilla JS)

WebTransport + WebCodecs decoder

Canvas rendering, input via POST

Exponential backoff reconnect

Architecture (copy this pattern)
┌─────────────────────────────────────────────────────┐
│                   Linux Host                        │
│                                                     │
│  Qt GUI ──D-Bus──► Daemon (Rust, Tokio async)       │
│                        │                            │
│              ┌─────────┼──────────┐                 │
│           Capture    Encode    Transport             │
│         (virtual    (GStreamer  (Axum HTTP +         │
│          output /    H.264)     UDP + AOA +          │
│          portal /               WebTransport)        │
│          EVDI)                  │                   │
│                        │        │                   │
│                    Input Inject ◄── reverse input   │
│                  (uinput/portal)                    │
└─────────────────────────────────────────────────────┘
         │ UDP/AOA/WebTransport/MPEG-TS
┌────────▼────────────────────────────────────────────┐
│              Android / Browser Client               │
│  Discovery → Pairing → Decode (MediaCodec) →        │
│  Render → Input dispatch (WebSocket/POST)           │
└─────────────────────────────────────────────────────┘

Copy
Rust workspace crates (one responsibility each):

Crate	Does
orbiscreen-core	Config, session detection, BGRA conversion, XDG paths, shared memory, port math, status/doctor reports
orbiscreen-display	EVDI virtual DRM connector, framebuffer → BGRA pump
orbiscreen-capture	Virtual output creation + frame grab (portal, KWin, wlroots, X11)
orbiscreen-encode	GStreamer H.264 pipelines (NVENC/VA-API/x264), bitrate/GOP tuning
orbiscreen-input	Input injection (uinput, XTEST, wlroots protocols, portal RemoteDesktop)
orbiscreen-transport	HTTP/UDP/WebTransport/AOA server, mDNS, pairing, token auth, per-client routing
orbiscreen-daemon	Binary wiring all crates; D-Bus service; systemd integration; doctor diagnostics
Key design decisions to replicate:

Daemon exposes D-Bus; GUI and CLI are thin clients over it — GUI never touches the stream directly

Per-client virtual output (not shared): each connected device gets its own virtual monitor

Reliable stream for IDR/keyframes only; P-frames go on lossy datagrams — this is the core latency trick

Bounded mpsc channel for encode fan-out: slow clients fast-forward to next keyframe, never block the encoder

No zero-copy between pipeline stages — simpler lifetime management at cost of one extra copy per frame

Token in URL hash (#token=) not query string — keeps it out of server access logs


