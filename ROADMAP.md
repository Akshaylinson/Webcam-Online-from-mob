# Roadmap

## ✅ Completed

| Feature | Where |
|---|---|
| GUI launcher — device picker, one-click connect, no terminal | `gui/launcher.py` |
| Auto device discovery over USB and WiFi | `gui/discovery.py` |
| Connection profiles (save device settings per phone) | `gui/profiles.py` |
| Multi-device dashboard | `gui/dashboard.py` |
| Session recording with timestamps | `gui/recording.py` |
| Scheduled screen recording (fixed duration via `--time-limit`) | `gui/recording.py` |
| Recording playback (▶ Play button in Recordings tab) | `gui/launcher.py` |
| Phone as webcam (`--video-source=camera` + `--v4l2-sink`) | `gui/webcam.py` |
| Camera torch toggle while webcam streams | `gui/webcam.py` |
| Camera facing selection (front / back) | `gui/webcam.py` |
| App testing automation hooks (screenshot, shell, APK install) | `gui/automation.py` |
| Inline screenshot viewer popup | `gui/launcher.py` |
| Second Screen — GNOME virtual monitor streamed to phone | `gui/secondscreen.py` |
| System tray with balloon notifications | `gui/launcher.py` |
| Dark / Light theme toggle | `gui/launcher.py` |

## 🔲 Planned

- **Relay server** — self-hosted ADB-over-internet tunnel so you can connect to your phone outside your home network
- **WebRTC viewer** — stream scrcpy output to a browser tab, no app needed on the viewer side
- **Device farm management UI** — batch ADB commands across multiple connected devices simultaneously
- **ADB wireless pairing (Android 11+)** — `adb pair` with pairing code input, no USB needed for first-time setup
- **Profile auto-apply on connect** — when a known device connects, auto-launch mirror with its saved profile
