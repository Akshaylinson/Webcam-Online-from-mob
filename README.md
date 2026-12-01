# scrcpy Product Layer

A product built on top of [scrcpy v5.0.1](https://github.com/Genymobile/scrcpy) — turning a powerful CLI tool into a full desktop experience for Android mirroring, camera streaming, and device management.

## What This Is

scrcpy is an open-source tool that mirrors and controls Android devices over USB or WiFi with no root required. This project wraps and extends it into a proper product.

## What's Being Built

- **GUI launcher** — device picker and one-click connect, no terminal needed (Tauri/PyQt)
- **Auto device discovery** — detect phones over USB and WiFi automatically
- **Connection profiles** — save settings per device
- **Multi-device dashboard** — mirror and control multiple phones at once
- **Phone as webcam** — stream your phone camera into OBS, Zoom, or any app via v4l2
- **Session recording** — record with timestamps and annotations
- **Remote relay** — connect to your phone outside your local network

See [ROADMAP.md](./ROADMAP.md) for the full feature plan.

## Requirements

- Linux x86_64
- Android device with USB debugging enabled (or ADB over WiFi)
- Download the scrcpy binaries from the [official releases](https://github.com/Genymobile/scrcpy/releases/tag/v5.0.1) and place them here:
  - `scrcpy`
  - `adb`
  - `scrcpy-server`

## Quick Start

```bash
# Connect via USB
./scrcpy

# Connect via WiFi (replace with your phone's IP)
./adb connect 192.168.1.x:5555
./scrcpy

# Use phone as webcam
./scrcpy --video-source=camera --v4l2-sink=/dev/video0
```

## License

scrcpy is licensed under the [Apache 2.0 License](./LICENSE).  
This project layer is built on top of it — see LICENSE for details.
