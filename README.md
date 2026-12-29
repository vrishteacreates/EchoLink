# EchoLink

EchoLink sends text messages between two devices **without Internet, Wi-Fi,
Bluetooth, USB, mobile data or servers**. It uses two physical channels:

- **Sound (main mode):** FSK audio at 1200 / 2200 Hz, 150 / 300 / 600 bit/s,
  played through the speaker and decoded from the microphone.
- **Light (secondary mode):** on/off flashes (screen or Android flashlight),
  read by the camera. Up to 160 bytes per message.

The user interface is built with Kivy (Python, no `.kv` files). All signal
processing is done locally in NumPy (SciPy is optional).

## Run on Windows

```
python -m pip install -r requirements.txt
python main.py
```

### Windows EXE (no Python needed)

A built copy is in `dist/EchoLink/`. Start it with `dist/EchoLink/EchoLink.exe`.
Copy or zip the **whole** `dist/EchoLink` folder (about 290 MB); the EXE does
not work alone.

To rebuild it: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build_exe.ps1`
(uses `echolink.spec`, needs `pyinstaller`). Settings, history and logs still
go to `%APPDATA%\EchoLink`.

### Android APK

A prebuilt debug APK (`EchoLink-1.0-android-debug.apk`, about 57 MB) is
available permanently from GitHub Releases:
https://github.com/vrishteacreates/EchoLink/releases/download/v1.0.0/EchoLink-1.0-android-debug.apk
(also attached to GitHub Actions run #8's **echolink-apk** artifact for 30
days). Keep a local copy of the downloaded APK; it is a build artifact and is
ignored by git (not committed to the repository). It contains both
`arm64-v8a` and `armeabi-v7a` libraries.

`buildozer.spec` is ready and the APK build now works. Buildozer only runs on
Linux, so the APK is built on GitHub's servers with the workflow
`.github/workflows/build-apk.yml`:

1. Push the project to a GitHub repository (branch `main` or `master`).
2. Open the repository on GitHub, click **Actions**, then **Build Android APK**.
3. Click **Run workflow** and wait for the green check (about 28 minutes).
4. Open the finished run and download the **echolink-apk** artifact (a ZIP).
5. Unzip it and copy `echolink-1.0-*.apk` to the phone.

The build downloads the Android SDK/NDK (Internet is needed for the build
only; the app itself runs offline). The build uses `p4a.branch = develop`
(pinned to commit `94e0daf`, API 36, NDK 29) because p4a master currently
fails with pip 26.3 (`ImportError: capture_logging`).

The APK was built and its contents were checked (app modules, fonts, native
libraries for both architectures). On 2026-12-29 the user installed it on a
real Android phone and confirmed the phone ↔ laptop test works. The Light Mode
camera/torch paths should still be checked on the device if they have not been
used yet — see the two-device test below.

To build locally in WSL2/Ubuntu instead: `bash scripts/build_apk.sh`.

## Two-device test: phone and laptop

The phone needs an APK (the `.exe` is Windows-only). Install
`dist/echolink-1.0-arm64-v8a_armeabi-v7a-debug.apk` on the Android phone:

1. Copy the APK to the phone (USB, file transfer or download from the GitHub
   Actions artifact). Allow "install unknown apps" for the file manager when
   Android asks, then open the APK and install EchoLink.
2. Start the app on the phone and grant **Microphone** and **Camera** when
   asked (camera is used by Light mode and the flashlight). If a permission
   was denied: Android Settings > Apps > EchoLink > Permissions.
3. Start the laptop app with `dist\EchoLink\EchoLink.exe` (or
   `python main.py`). The laptop does not need Python for the EXE.
4. On both devices check **Settings**: **Send speed (bit rate)** = `Slow — 150`
   (or `Normal — 300`; 600 is best-effort only), speaker volume around 55 %,
   phone media volume around 60–70 %, phone silent mode off. Keep the room
   quiet and put the devices 10–30 cm apart.

**Laptop → phone (sound):**
1. On the phone tap **Receive via Sound** (Dashboard) or **Receive Message**
   (Sound Mode). It should say listening and the microphone level meter moves.
2. On the laptop type a short message (e.g. `hello phone`) and tap
   **Send via Sound**. The laptop plays an FSK chirp for a few seconds.
3. Wait for the phone to show **Message received via sound** / the new
   message in History. The phone keeps listening; tap **Stop Listening** (or
   **Stop**) before the next turn if you want a clean turn-taking check.

**Phone → laptop (sound):**
1. On the laptop tap **Receive via Sound** (Dashboard) or **Receive Message**
   (Sound Mode), then on the phone type a message and tap **Send via Sound**.
2. Hold the phone speaker near the laptop microphone (built-in microphone
   array) and wait for the laptop to show the received message. Tap **Stop**
   on the laptop when done.

**If sound fails:** try `Slow — 150`, raise/lower both media volumes slightly,
move the devices closer, or use the other direction. As a fallback, open
**Light Mode** on both devices: on the receiver tap **Start Camera** (grant
camera permission), and on the sender choose **Screen Flash** (or
**Flashlight** on the phone), aim the sender's screen/LED at the receiver's
camera in a dim room, keep it inside the cyan frame / steady, and tap
**Send Message**. Light messages are limited to 160 bytes and take a few
seconds to about 2 minutes depending on cell size.

Status (2026-12-29): the user installed the APK on a real phone and confirmed
the phone ↔ laptop test works. If Light Mode (screen flash / flashlight →
camera) has not been exercised yet, verify that separately on the phone.

- Settings and the message history are stored in `%APPDATA%\EchoLink`
  (`settings.json`, `history.db`, `logs/echolink.log`). Set the environment
  variable `ECHOLINK_DATA_DIR` to use a different folder.
- To send: type a message on the Dashboard (or Sound / Light page) and press
  **Send via Sound** or **Send via Light**.
- To receive: press **Receive via Sound** (or start the camera for light) on
  the other device first, then send the message.
- Hold the devices close together and keep the room quiet. `Slow - 150` is
  the most reliable speed in a noisy room.

## Tests

```
python -m pytest -q
```

Hardware tests (real speaker -> air -> microphone and real webcam; they set
the Windows speaker volume to 60 % for their duration and restore it):

```
ECHOLINK_HARDWARE_TESTS=1 python -m pytest tests/test_hardware_loopback.py
```

## Project layout

```
main.py        entry point
core/          protocol, sound modem, light modem, storage, platform bridges
ui/            theme, widgets, pages, app shell (ui/app.py)
assets/fonts/  bundled fonts (assets/icon.png / icon.ico are the app icon)
tests/         unit tests and simulated-channel tests
scripts/       make_icon.py, build_exe.ps1, build_apk.sh
echolink.spec  PyInstaller build file (Windows EXE)
buildozer.spec Android APK build file
dist/EchoLink/ built Windows EXE
```

`PROJECT_STATUS.md` has the full feature list, test results and remaining
work.

## How the sound link works

1. Text is converted to a frame: 16-bit SYNC `0xD391`, 2-byte length, UTF-8
   payload (1..512 bytes), CRC-16/CCITT-FALSE.
2. The frame is sent as continuous-phase 2-FSK with a 32-bit alternating
   preamble.
3. The receiver tracks the noise floor, captures a burst above it, tries to
   decode early, and re-tries other bit rates when "try other bit rates" is
   on. Each bit is decided from the energy of the two tones over one symbol
   with a Hann-tapered window (non-coherent, so phase shifts do not break
   it; the taper makes the decision resist room echo and speaker decay).
4. When the CRC fails, the decoder tries to **repair** the frame: the 12
   bits with the smallest tone separation are flipped back one or two at a
   time. A repair is accepted only when the frame then passes the length,
   CRC and UTF-8 checks. Frames with more damage are reported as errors.

## Known limitations

- Real acoustic reception is the weakest part: with the built-in speaker and
  microphone array in a normal room, weak room noise can still cause a CRC
  error or a missed detection. 150 bit/s is the safest setting; 600 bit/s is
  best-effort only. Keep the devices close and the room quiet.
- On one device, turn Receive on and keep the app in front while it sends.
  The app accepts its own sound as a received message in that case.
- CRC repair fixes at most 2 weak bits per frame.
- Light messages are limited to 160 bytes (about 2 minutes at 80 ms per cell).
- The Android debug APK is built and the user confirmed the phone ↔ laptop
  test works on a real phone (2026-12-29). Light Mode camera/torch reception
  should still be verified on the phone if not already tested.
- The Windows EXE builds and starts (`Start application main loop` in the
  log), but sending/receiving from the EXE was not run. Its first start took
  about 25 s on the build laptop; later starts were not measured.
- Emoji rendering depends on the system/font fallback.

## Hardware tests: what was verified

See `PROJECT_STATUS.md`, section 5. Summary: the webcam test passes. The
acoustic loopback now decodes messages end to end on 300 and 150 bit/s
(9 of 9 real trials after the tapered-window and receiver fixes, and one
full run through the app window), but it is still sensitive to room noise.
