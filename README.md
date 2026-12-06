# scrcpy Product Layer

A full desktop product built on top of [scrcpy v5.0.1](https://github.com/Genymobile/scrcpy) — turning a powerful CLI tool into a GUI-driven experience for Android mirroring, camera streaming, device management, and test automation.

## Features Implemented

| Feature | Module | Description |
|---|---|---|
| GUI Launcher | `gui/launcher.py` | PyQt6 desktop app — tabbed interface, no terminal needed |
| Auto Device Discovery | `gui/discovery.py` | Detects USB and WiFi devices via `adb devices` + `adb connect` |
| Connection Profiles | `gui/profiles.py` | Save per-device settings (FPS, bitrate, size) as JSON |
| Multi-Device Dashboard | `gui/dashboard.py` | Launch and manage multiple scrcpy sessions simultaneously |
| Session Recording | `gui/recording.py` | Record with timestamps via `--record`, browse saved recordings |
| Scheduled Recording | `gui/recording.py` | Fixed-duration recording via `--time-limit`; auto-stops after set seconds |
| Recording Playback | `gui/launcher.py` | Play recordings inline via mpv or xdg-open from the Recordings tab |
| Phone as Webcam | `gui/webcam.py` | Stream phone camera to `/dev/videoX` via v4l2loopback |
| Camera Torch Toggle | `gui/webcam.py` | Turn the phone flash/torch on while webcam streams, off when it stops |
| App Testing Automation | `gui/automation.py` | Screenshot, ADB shell, APK install, package listing API |
| Screenshot Viewer | `gui/launcher.py` | Inline popup preview of captured screenshots in the Automation tab |
| Second Screen | `gui/secondscreen.py` | Extend the GNOME desktop onto an Android phone with pointer and touch input |
| System Tray | `gui/launcher.py` | App lives in the system tray; balloon notifications for recording events |
| Dark / Light Theme | `gui/launcher.py` | Toggle dark or light theme from the View menu or tray right-click menu |

## Project Structure

```
scrcpy-linux-x86_64-v5.0.1/
├── main.py                  # Entry point — run this
├── requirements.txt
├── gui/
│   ├── launcher.py          # Main PyQt6 window
│   ├── discovery.py         # USB + WiFi device discovery
│   ├── profiles.py          # Per-device connection profiles
│   ├── dashboard.py         # Multi-device session manager
│   ├── recording.py         # Session recording with timestamps
│   ├── webcam.py            # Phone as webcam (v4l2)
│   ├── automation.py        # Testing hooks (screenshot, shell, APK)
│   └── secondscreen.py      # Phone as second monitor (GNOME Mutter, PipeWire and H.264)
├── scrcpy                   # ← download from official releases
├── adb                      # ← download from official releases
└── scrcpy-server            # ← download from official releases
```

## Requirements

- Linux x86_64
- Python 3.10+
- Android device with USB debugging enabled (or ADB over WiFi)
- Download the scrcpy binaries from the [official releases](https://github.com/Genymobile/scrcpy/releases/tag/v5.0.1) and place them in the project root:
  - `scrcpy`
  - `adb`
  - `scrcpy-server`

For the webcam feature, also install the v4l2loopback kernel module:

```bash
sudo apt install v4l2loopback-dkms
```

For Second Screen on GNOME Wayland, install the capture dependencies. On Ubuntu:

```bash
sudo apt install python3-dbus python3-gi gir1.2-gstreamer-1.0 gstreamer1.0-pipewire gstreamer1.0-plugins-base gstreamer1.0-plugins-ugly
```

Second Screen uses VA-API H.264 encoding when GStreamer exposes a working `vah264lpenc` or `vah264enc` and `h264parse`. This requires a suitable VA driver for the host GPU. Check with `gst-inspect-1.0 va`. The desktop verifies the first encoded frame and falls back to x264 if initialization fails. The selected encoder appears in the Second Screen log.

Build the receiver with JDK 17 and Android SDK 34 using `cd android && ./gradlew assembleDebug`. Open the **Second Screen** tab, select your phone, choose **Install App on Phone**, then **Start Second Screen**. The receiver fills the phone with the GNOME virtual monitor once its first frame appears.

## Installation

```bash
pip install -r requirements.txt
```

## Quick Start

```bash
# Launch the GUI
python3 main.py
```

### GUI Tabs

- **Devices** — see all connected USB/WiFi devices, connect by IP, launch mirror or recording
  - **Scheduled Recording** — set a duration (seconds) and start a fixed-length recording; auto-stops when time is up
- **Dashboard** — view and stop all active scrcpy sessions
- **Profiles** — save per-device settings (FPS, bitrate, resolution, stay-awake)
- **Webcam** — stream phone camera into OBS, Zoom, or any v4l2-compatible app
  - **Torch toggle** — optional checkbox to turn the phone flash on while streaming (off by default)
- **Recordings** — browse all saved session recordings; click **▶ Play** to open in mpv or your default video player
- **Automation** — take screenshots (with inline popup preview), run ADB shell commands, install APKs, list packages
- **Second Screen** — extend the GNOME desktop onto the phone. Stop the session to adjust FPS, resolution or bitrate, then start it again.
- **System Tray** — the app minimises to the system tray; right-click for theme toggle, show, or quit
- **Dark / Light Theme** — toggle from **View → Switch to Dark/Light Theme** in the menu bar or from the tray menu

### CLI (still works)

```bash
# Connect via USB
./scrcpy

# Connect via WiFi
./adb connect 192.168.1.x:5555
./scrcpy

# Use phone as webcam
./scrcpy --video-source=camera --v4l2-sink=/dev/video0
```

## Tests

```bash
python3 -m unittest discover -s tests -v
cd android
./gradlew assemble lint
./gradlew connectedDebugAndroidTest
```

The Android test uses a connected phone or emulator and serves a single H.264 frame over loopback. It checks that the receiver presents the frame while the sender is idle and forwards a drag in order.

## Roadmap

See [ROADMAP.md](./ROADMAP.md) for planned features including remote relay, WebRTC viewer, and device farm management.

## License

scrcpy is licensed under the [Apache 2.0 License](./LICENSE).  
This product layer is built on top of it — see LICENSE for details.
