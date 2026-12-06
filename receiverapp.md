## Using the receiver

In Droidcast on Linux, select the phone in **Second Screen** and choose **Start Second Screen**. The default is 1920 × 1080 landscape at up to 60 FPS and 8000 kbps. To change it, stop the session, adjust the settings and start again. Try 1280 × 720 at 60 FPS and 4000 kbps when motion is uneven. The receiver opens automatically. Its port fields and Disconnect button disappear when Android renders the first desktop frame.

Open **Settings → Displays** in GNOME to see which edge the phone shares with your main display. Move the desktop pointer or drag a window across that edge. Touch the video on the phone to click or drag. Android **Back** opens the connection controls.

The current sender uses a GNOME Mutter virtual monitor, captures its pixels and cursor through PipeWire, and sends H.264 frames through ADB. Touch input returns through the same Mutter session. The sender tries the GStreamer VA H.264 encoders when the driver exposes them and falls back to x264 if initialization fails. The Second Screen log shows the selected encoder. The receiver logs its selected AVC decoder under the Android log tag `Droidcast`.

Still desktops retain their last picture. The sender briefly repeats a final picture to drain buffered decoders, then sends a compatibility frame about every three seconds of inactivity. Disconnecting the receiver leaves the GNOME display available for reconnect. The Android screen follows its normal timeout once the session ends. USB charging continues under the phone’s existing settings.

The original design notes follow.

---

Complete Plan — DroidCast Android Receiver App
Project Structure
scrcpy-linux-x86_64-v5.0.1/
└── android/                        ← new subfolder
    ├── gradlew                     ← downloads Gradle automatically
    ├── build.gradle.kts            ← project level
    └── app/
        ├── build.gradle.kts        ← app level
        └── src/main/
            ├── AndroidManifest.xml
            ├── java/com/droidcast/receiver/
            │   ├── MainActivity.kt
            │   ├── StreamService.kt   ← foreground service, keeps screen alive
            │   ├── AdbTunnel.kt       ← manages adb reverse tunnel
            │   ├── H264Decoder.kt     ← MediaCodec hardware decode
            │   └── InputSender.kt     ← touch → uinput on desktop
            └── res/

Copy
How It Works (No WebView, No Browser, No URL)
Linux DroidCast                        Android App
───────────────                        ────────────
GStreamer H.264 encode
    │
TCP server :9765 (raw H.264 NAL)
    │
adb reverse tcp:9765 tcp:9765 ────────► connects to localhost:9765
                                              │
                                        MediaCodec (hardware H.264 decode)
                                              │
                                        SurfaceView (full screen, zero copy)
                                              │
                                        Touch events → TCP :9766
    │◄──── adb reverse tcp:9766 tcp:9766 ─────
uinput inject → Wayland pointer

Copy
Tech Stack — Android App
Kotlin — standard Android language

MediaCodec — Android's native hardware H.264 decoder, same chip that plays YouTube. Zero latency overhead, no third party libs

SurfaceView — direct surface rendering, bypasses View system entirely, lowest possible latency

Foreground Service — keeps stream alive when screen is on

No Jetpack Compose, no ExoPlayer, no third party dependencies — pure Android SDK only, smallest possible APK

Tech Stack — Linux Side (replaces secondscreen.py)
GStreamer (already installed) — ximagesrc/pipewiresrc → vaapih264enc → raw TCP

Python asyncio — manages the TCP server and adb reverse tunnel

evdev/uinput — receives touch coordinates, injects as mouse events

What This Gives You vs OrbiScreen
Feature	OrbiScreen	DroidCast (this plan)
Transport	UDP/AOA/WebTransport	ADB TCP tunnel (USB + WiFi)
Video codec	H.264 GStreamer	H.264 GStreamer
Android decoder	MediaCodec	MediaCodec ✅ same
Renderer	SurfaceView	SurfaceView ✅ same
Input path	uinput/portal	uinput ✅ same
Latency	~50ms	~60-80ms (ADB adds ~10ms vs AOA)
Needs Android app install	Yes	Yes ✅ same
Needs Chrome/browser	No	No ✅ fixed
Needs IP/URL on phone	No	No ✅ fixed
What's Needed to Build
pip install evdev websockets — for input injection on Linux side

Gradle wrapper downloads itself on first ./gradlew assembleDebug

adb install android/app/build/outputs/apk/debug/app-debug.apk — one command to install on phone

The DroidCast GUI gets a new "Second Screen" tab that does: start GStreamer → adb reverse → show status

Limitations (honest)
Wayland virtual display: on your system (Wayland/GNOME), creating a true virtual monitor that the OS treats as a second display requires either gnome-randr (GNOME 46+) or a kernel-level virtual display driver. Without that, we use Xvfb — apps run in it but it's not in your main Wayland compositor's display layout, so you can't drag a window from your main screen onto it. You'd launch apps directly into it from DroidCast. This is the same limitation OrbiScreen has on GNOME Wayland without its GNOME Shell extension.

APK needs to be installed once via adb install — one command, done from the DroidCast GUI automatically