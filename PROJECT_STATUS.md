# EchoLink – Project Status

Last updated: 2026-12-29

## 1. Project overview

EchoLink is an offline communication app written in Python. Two devices exchange
text messages through **sound** (main mode, FSK audio) or **light** (secondary
mode, on/off screen or torch flashes). It uses no Internet, Wi-Fi, Bluetooth,
USB, mobile data or servers.

- UI: Kivy (Python, no `.kv` files, all custom widgets in `ui/widgets.py`).
- Signal processing: NumPy, optional SciPy.
- Sound hardware: `python-sounddevice` (PortAudio) on desktop; Android
  `AudioRecord` via PyJNIus; Android playback through Kivy `SoundLoader`.
- Camera: OpenCV on desktop; Kivy camera provider on Android.
- Storage: SQLite (history) and JSON (settings) in the per-user data folder.
- Target platforms: Windows and Android.

Folder layout:

```
main.py                 entry point (Kivy app launcher)
core/                   protocol, sound modem, light modem, storage, platform bridges
ui/                     theme, widgets, pages, app shell (ui/app.py)
assets/fonts/           bundled fonts (Rajdhani, Audiowide, ShareTechMono)
tests/                  pytest unit and simulated-channel tests
```

## 2. Completed features

### 2.1 Core engines (tested with pytest, simulated channels / fake devices)

- **Protocol** (`core/protocol.py`): SYNC `0xD391`, 2-byte length, UTF-8 payload
  up to 512 bytes, CRC-16/CCITT-FALSE. Rejects short, bad-length, truncated,
  CRC-error and bad-UTF-8 frames with clear error codes.
- **CRC-16** (`core/checksum.py`): table-driven plus reference implementation,
  verified against `0x29B1`.
- **Sound encoder** (`core/audio_encoder.py`): continuous-phase 2-FSK at
  1200/2200 Hz, 48 kHz, 150/300/600 bit/s, alternating preamble, silence
  padding, fade-out, WAV export, waveform preview.
- **Sound decoder** (`core/audio_decoder.py`): decimation, band-pass filter,
  sliding non-coherent tone correlators, 8 symbol alignments, preamble + SYNC
  search, CRC + UTF-8 + confidence checks, optional fallback to other bit rates.
  **Tapered window (NEW):** the one-symbol tone correlator now uses a Hann
  taper (strong middle, weak edges, built from three prefix-sum tone sums so
  it stays O(N)).  Room echo and the loudspeaker's slow decay leak mostly
  from the symbol edges, so this strongly reduces bit errors over the air.
  Tested: all speeds, noise down to -3 dB SNR, gain changes, DC offset, hum,
  clock drift, telephone band-pass (SciPy), corrupted and truncated frames,
  pure noise never decodes.
  **CRC repair:** when the checksum fails, the 12 least reliable frame
  bits are flipped back one or two at a time and the frame is checked again
  (length, CRC, UTF-8). Accepting a repaired frame therefore still needs a
  valid CRC. Tested: a -4 dB-noise frame fails with CRC without repair and is
  repaired to the correct text with `repaired_bits == 1`; 1/2 weak flips are
  repaired, 3 weak flips and strong wrong bits are rejected; a sweep of 400
  noisy frames produced no wrong text. Result objects carry `repaired_bits`.
- **Sound transmitter** (`core/audio_transmitter.py`): worker-thread playback
  in chunks, progress, stop/abort, volume clamp, desktop device selection and
  fallback, Android WAV + SoundLoader path (user confirmed working in the
  phone <-> laptop test, 2026-12-29).
- **Sound receiver** (`core/audio_receiver.py`): 100 ms blocks, noise-floor
  tracking, pre-roll, early decode, quiet-block end detection, retry other
  bit rates, clear error messages. Tested with a simulated mic and with the
  real microphone (see the loopback runs below).
  **Cooldown / settle (NEW):** after a message decoded while the sound is
  still playing, the receiver stays disarmed until the level drops to the
  noise floor. After a capture that ended quietly (message finished, or
  nothing found) it listens again at once, so a real sound right after a
  false noise trigger is not missed. For `SETTLE_SECONDS = 1.0` s after a
  capture the noise floor may rise by at most `SETTLE_RISE_DB = 3.0` dB per
  100 ms block: microphone AGC noise is tracked without a false trigger, and
  a real signal (much stronger) still triggers immediately.
- **Light encoder** (`core/light_encoder.py`): on/off keying, 60–150 ms cells,
  16-cell preamble, bit stuffing (max run 4), 160-byte light limit.
- **Light decoder** (`core/light_decoder.py`): resample, sliding mid-range
  normalisation, onset detection, start-time and cell-duration search, SYNC,
  unstuffing, CRC and UTF-8 checks. Tested with simulated cameras: 24/30/60 fps,
  jitter, exposure blur, auto-exposure drift, ambient light, low contrast.
- **Light transmitter** (`core/light_transmitter.py`): absolute-deadline cell
  timing, stop, callbacks. Tested with a fake clock.
- **Light receiver** (`core/light_receiver.py`): centre-region brightness,
  contrast trigger, periodic decode, silence timeout, camera error handling.
  Tested with fake cameras.
- **Storage** (`core/message_history.py`, `core/settings_store.py`,
  `core/paths.py`): SQLite history (filters, search, trim, delete, clear),
  validated JSON settings, per-user data paths. Tested.
- **Android bridge** (`core/android_bridge.py`): runtime permissions,
  `AudioRecord` capture, Camera2 torch. The permission and microphone-capture
  path was exercised in the user's phone <-> laptop test (2026-12-29);
  camera/light/torch paths still need explicit on-device verification.

### 2.2 Interface (exists, startup and navigation smoke-tested)

- **UI kit** (`ui/theme.py`, `ui/widgets.py`): full dark navy / cyan / purple
  design system, vector icons, buttons, cards, chips, sliders, toggles,
  segmented controls, status orb, waveform scope, level meter, cell strip,
  camera preview, animated background, toasts, modal dialogs, text input.
- **Pages**: Dashboard, Sound Mode, Light Mode, Signal Visualizer, Message
  History, Settings.
- **Application shell** (`main.py`, `ui/app.py`) – NEW:
  - Kivy app class + controller with clean start / pause / stop.
  - Responsive navigation: sidebar on wide landscape windows, bottom tab bar
    on narrow or portrait windows. Six pages reachable in both layouts (the
    visualizer nav label is "Signals").
  - Page switching calls `on_enter` / `on_leave` and updates nav highlight.
  - Status handling: Ready, Listening, Transmitting, Receiving, Decoding,
    Message Received, Transmission Error. "Received" and "Error" show for a
    few seconds, then the status returns to the real engine state.
  - Sound send: input validation, worker transmit, progress, stop, history
    entry (ok / cancelled / error), toasts, page updates.
  - Sound receive: start/stop listening, microphone level and waveform to the
    pages, automatic decode result to history + toast + status, error messages
    shown to the user. A message is also accepted while our own speaker is
    still playing, because the receiver usually decodes it before playback
    ends. This lets one device test the link with listening on while it sends
    (the same device then shows the message as "received").
  - Light send: input validation (160-byte limit), optional 3-2-1 countdown,
    full-screen black/white flash overlay for screen flash mode, Android torch
    mode when available, tap-to-stop, progress, history entry.
  - Light receive: camera start/stop, live preview + brightness/contrast to the
    page, decoded message to history + toast + status, camera error messages.
  - Message history: every sent and received message is stored and refreshes
    the Dashboard and History pages.
  - Clipboard copy for messages, toasts, confirm/select dialogs.
  - Android runtime permission requests (microphone, camera) before use.
  - All engine callbacks are moved to the main thread with `Clock.schedule_once`.
  - Logging to console and to `<data folder>/logs/echolink.log`.
- **Signal Visualizer page** (`ui/page_visualizer.py`) – NEW:
  - Status orb, status title/detail and mode chip (SOUND / LIGHT / STANDBY).
  - Sound signal card: live waveform scope (microphone in cyan, outgoing FSK
    signal in amber), signal level meter with dB value, state chip
    (Idle / Microphone / Capturing / Decoding / Transmitting NN% / Sending NN%)
    and an info line with byte counts, bit rate and duration.
  - Light signal card: cell strip preview of the light transmission, camera
    brightness meter and brightness/contrast readout while receiving, state
    chip (Idle / Camera on / Capturing light / Flashing NN%) and info line.
  - Last decoded signal card with a copy button; for sound messages it shows
    how many weak bits were repaired.
  - History detail: received sound messages are stored with the repair count
    in the history entry (also shown on the Sound page).
  - The page only reads the events the controller already sends to every page,
    so it works without hardware too.

## 3. Incomplete / missing features

- **Dedicated Send Message and Receive Message pages**: send/receive controls
  exist inside Dashboard, Sound Mode and Light Mode, not as separate pages.
- **About Application page**: only a card at the bottom of Settings.
- **Android APK packaging**: DONE (2026-12-29). GitHub Actions run #8
  (`52473270632`) succeeded and produced
  `echolink-1.0-arm64-v8a_armeabi-v7a-debug.apk` (about 57 MB, artifact
  `echolink-apk`, expires 2027-01-28; the APK itself is gitignored and kept
  as a local build artifact, not committed). Built with
  `buildozer.spec`: `p4a.branch = develop` pinned to commit
  `94e0dafad0c5e76a7f2ce4afd2630e41f3cb8ef9`, Android API 36, NDK 29,
  architectures arm64-v8a + armeabi-v7a, requirements
  `python3,kivy,numpy`, permissions RECORD_AUDIO + CAMERA. The package
  contents were checked (compiled app modules in `assets/private.tar`, fonts,
  icon, native SDL/Python libraries for both ABIs). The user installed it on
  a real Android phone and confirmed the phone <-> laptop test works
  (2026-12-29); Light Mode camera/torch paths were not separately recorded.
  The earlier 7 build failures were Buildozer/p4a
  environment issues; the final blocker was p4a master's pip 26.3
  `capture_logging` ImportError, fixed by using p4a develop (see
  https://github.com/kivy/python-for-android/issues/3411).
- **Windows EXE packaging**: DONE (2026-12-28). `echolink.spec`,
  `scripts/make_icon.py` (draws `assets/icon.png` and `icon.ico`),
  `scripts/build_exe.ps1`. Built with PyInstaller 6.22.3 into
  `dist/EchoLink/EchoLink.exe` (one-folder build, 293 MB, cv2 126 MB and
  scipy 68 MB are the largest parts). Start check: the EXE started, Kivy
  loaded fonts and GL, and the log shows `Start application main loop`
  with no traceback (first start about 25 s). A crash on launch from the
  Desktop shortcut (`maximum recursion depth exceeded` caused by
  `logging.StreamHandler(sys.stdout)` when `sys.stdout` is `None`) was
  found and fixed in `main.py`. Sending / receiving from the EXE and a
  second copy on another Windows PC were not tested.
- **Real hardware verification**: webcam capture test passes on this laptop.
  Speaker -> microphone loopback tests are flaky on this laptop before the
  tapered-window and receiver fixes; after those fixes 9/9 real loopback
  trials decoded (see section 5). Phone <-> laptop test confirmed working by
  the user on 2026-12-29 (installed APK on a real Android phone).
- **UI tests**: none in `tests/`; only an ad-hoc startup/navigation smoke
  script was used (not saved in the project).

## 4. Known bugs and limitations

- No known failing tests.
- Startup takes about 2.5 seconds before the first frame on this laptop
  (fonts + all pages are built at start).
- Light messages are limited to 160 bytes (about 2 minutes at 80 ms per cell).
- 600 bit/s sound mode is best-effort over real laptop audio (echoes).
- Real acoustic reception on this laptop is marginal and varies over time:
  with the speaker at 60 % and the built-in microphone array, messages
  sometimes decode and sometimes fail with a CRC error or are not detected
  (see section 5). Room noise in the 800-2800 Hz band changes during the day.
- CRC repair fixes at most 2 weak bits per frame. Frames with more damage are
  still reported as CRC errors (this is intended).
- The Android sound path (permissions, `AudioRecord` capture, WAV/SoundLoader
  playback) is confirmed working in the user's phone <-> laptop test
  (2026-12-29). Android camera/light/torch paths still need explicit on-device
  verification.
- Emoji rendering depends on the system/font fallback.

## 5. Testing results

### Automated tests
Command: `python -m pytest -q`
- Latest run after the CRC repair and the Signal Visualizer page:
  **163 passed, 4 skipped** in 10.5 s.
  (4 skipped = hardware loopback / real camera tests, off by default.)
- New tests: `test_noise_damaged_frame_is_repaired` (0 dB noise, seed 4:
  CRC error without repair, correct text with repair, 1 repaired bit),
  `test_repair_only_touches_the_least_reliable_bits` (1 / 2 weak flips fixed,
  3 weak flips rejected, strong wrong bits never flipped),
  `test_repair_does_not_change_good_frames`. The old
  `test_corrupted_payload_bit_is_detected` was replaced: a single damaged bit
  is now repaired instead of reported (CRC still detects all heavier damage).

### Startup and navigation smoke test (Windows, temporary script, not in repo)
Run on 2026-12-28 with a temporary data folder and **no** audio or camera
hardware started:
- App starts, all five pages build, Dashboard opens first.
- Desktop layout: sidebar left of content, nav order correct.
- Mobile layout (window resized to 420 x 760): bottom tab bar below content,
  5 tabs, page switching works.
- Window resized back to landscape: sidebar layout returns.
- Navigation across all pages works; active nav highlight follows.
- Status changes (ready / received / error) work.
- Empty and too-long messages are rejected for sound and light.
- Toasts, select dialog, confirm dialog, clipboard copy work.
- History records for sent and received (sound and light) messages appear.
- Flash overlay countdown, flash mode, hide, and countdown cancel work.
- Result: 39 checks passed, 0 failed. No tracebacks.

### Signal Visualizer smoke test (Windows, temporary script, not in repo)
Run on 2026-12-28 after adding the page, with a temporary data folder,
window 1300 x 800 then resized to 420 x 760, **no** audio or camera hardware:
- 6 pages; nav order: home, sound, light, visualizer, history, settings;
  6 sidebar buttons and 6 bottom-tab buttons.
- Navigation across all pages works; the active highlight follows.
- Simulated events fill the page correctly: listening / receiving / decoding
  states, waveform values and dB label, transmit start / progress / done /
  error, received message readout incl. "2 weak bits repaired", light send
  cell preview, camera searching / receiving, brightness and contrast readout,
  light message readout, and global status changes (orb, title, mode chip).
- Microphone waveform events are ignored while our own sound is playing.
- Mobile layout: all 6 tab labels fit (widest "Settings": 56 of 80.8 px).
- Result: 49 checks passed, 0 failed. No logged errors.
- Visual look was not reviewed by eye (no screenshots).

### Real launch
`python main.py` launched on Windows 11: window opened, main loop started,
log shows no errors (`logs/echolink.log`).

### Bugs found by real user tests (2026-12-28): same-laptop message not received
Report: "the sound is going but message is not receiving in the laptop itself".
The user's test log (`logs/echolink.log`, 15:41-15:42) showed strong triggers
(band -36..-38 dB, noise floor -70..-75 dB) and `crc` failures for the test
text "hello 123" (300 bit/s, 9 bytes).  Three separate causes were found and
fixed:

1. **Own message dropped.** `EchoLinkController._audio_message` returned early
   while `audio_tx.is_busy` was true ("ignore own transmission").  A real
   loopback showed the receiver decodes the message 0.14-0.22 s BEFORE
   playback finishes (`on_done`), so with send + receive in the same app every
   decoded message was thrown away.  Fix: guard removed from `_audio_message`
   and `_audio_error`.
2. **Bit errors over the air (room echo).**  Captured buffers were analysed
   against the known sent frame.  With the old rectangular 1-symbol window
   the real signal had 1-8 wrong bits per frame (mostly low margin, some
   confident wrong bits at index 129 / payload bit 65, outside the 12 repair
   candidates).  With a Hann-tapered window the same captures have 1-2 wrong
   bits, both inside the weakest 12, so the existing CRC repair decodes them.
   Unit test `test_noise_damaged_frame_is_repaired` now uses -4 dB noise (at
   0 dB the tapered decoder needs no repair any more).
3. **Receiver missed a sound after a false trigger.**  The receiver could
   only re-arm on a quiet block, so a real transmission that started right
   after a capture (or noise trigger) was ignored for its whole length.
   Fix: listen again immediately after a capture that ended quietly; only
   wait for quiet after an early decode (sound still playing).  AGC noise
   after a capture is handled by the capped noise-floor rise (settle).

The receiver now logs each trigger, decoded message and failed decode to
`logs/echolink.log` (`echolink.audio`).

Checked (same day, Windows, system volume 100 %, app volume 0.55, message
"hello 123" / "Hello good morning", speaker 20-30 cm from the mic array):
- Real loopback trials after the fixes: 9 of 9 decoded at 300 and 150 bit/s
  ("hello 123": 4x 300, 3x 150; "Hello good morning": 2x 300), repaired
  bits 0-2, confidence 0.73-0.82, no error reported in 5 of 5 trials with a
  0.6-1.0 s start delay and a 4 s wait after the message.
- Real Kivy app run (temporary script, temp data folder): Sound page,
  Receive on, Send "hello 123" -> last received text "hello 123", meta
  "Received via sound · 300 bit/s · confidence 76%", history has both the
  sent and the received entry.
- `python -m pytest -q` -> 163 passed, 4 skipped.
- Not tested: the user's own app window with the new code (it must be closed
  and started again), phone-to-laptop, loopback at lower system volume.

### Real hardware tests (Windows, 2026-12-28, user approved)
Command: `ECHOLINK_HARDWARE_TESTS=1 python -m pytest tests/test_hardware_loopback.py`
The test sets the Windows speaker volume to 60 % for its duration and toggles
it back after each test (checked: 18 % before and after).

First run (17.7 s):
- Acoustic loopback, receiver and sender both 150 bit/s: PASSED
  (text and emoji decoded, device speakers/microphone).
- Acoustic loopback, receiver and sender both 300 bit/s: PASSED.
- Acoustic fallback test (receiver 150 bit/s, sender 300 bit/s): FAILED
  with a CRC error from the receiver.
- Real webcam frames (OpenCV): PASSED.

Repeated runs a few minutes later (same command, and repeated single
loopback runs at 150 bit/s): all three acoustic tests FAILED with CRC or
"no signal" errors. The webcam test was not repeated (it passed in the
first run).
The captured audio shows a weak signal: background noise in the 800-2800 Hz
tone band was about -55 dBFS at some moments, close to the received signal
level. A sweep of sender volume (0.35 / 0.50 / 0.70 / 0.90 at 60 % system
volume) did not give a reliable setting.

These runs were made BEFORE the tapered-window and receiver fixes below.
Diagnosis of those failed captures: the full frame was captured with 1-8
wrong bits (room echo / loudspeaker decay near the symbol edges), or the
capture stopped too early or started after a false noise trigger.  The CRC
repair, the tapered window and the receiver re-arm fix were added for these
cases; after those fixes the real loopback decoded 9 of 9 trials (see "Bugs
found by real user tests" above).  The `ECHOLINK_HARDWARE_TESTS=1` pytest
file has not been re-run since the fixes.

### Android APK build (GitHub Actions, 2026-12-29)
- Workflow run #8 (`52473270632`, commit `27d3cbc`) succeeded after 7 failed
  runs; steps through `Upload APK` all succeeded.
- Built with `buildozer android debug`, produced
  `echolink-1.0-arm64-v8a_armeabi-v7a-debug.apk` (57,262,437 bytes; artifact
  zip 57,097,297 bytes, artifact id `18124539791`, expires 2027-01-28).
- Local copy: `echolink-1.0-arm64-v8a_armeabi-v7a-debug.apk` (project root;
  ignored by git, not committed).
- Zip inspection: AndroidManifest.xml and 3 DEX files present; both ABIs have
  `libpython3.14.so`, SDL2 and support libraries; `assets/private.tar`
  contains `main.pyc`, all `core/*.pyc`, all `ui/*.pyc`, fonts and icon.
- User installed the APK on a real Android phone and confirmed the
  phone <-> laptop test works on 2026-12-29. Exact phone model, Android
  version, bit rates and which directions were tried were not recorded.
  A separate apksigner check was not run; Android accepted and installed it.

### User on-device verification (2026-12-29)
- User reported: the installed Android APK works in the phone <-> laptop
  test. This confirms the APK installs, launches, requests permissions and
  exchanges messages in the tested setup (sound path).
- Still not explicitly verified on the phone: Light Mode camera reception,
  screen-flash transmission, flashlight/torch control, and long messages at
  every bit rate.

### Not tested
- Visual look of the window was not reviewed by eye (no screenshots).
- Real sound Send/Receive from two separate apps/devices at the same time
  (the app run above used the same window with listening on while sending).
- Loopback at other system volumes (the verified runs used 100 % system
  volume, app volume 0.55; earlier runs at 60 % system volume had more `crc`
  and `no_signal` failures with the old decoder).
- Real camera light reception, screen-flash reception, Android torch
  (Android Light Mode not explicitly recorded in the user's test).
- The Windows EXE sending/receiving in a two-device test (the user's
  phone <-> laptop test may have used `python main.py` or the EXE; not
  recorded).

## 6. Remaining tasks

1. Phone <-> laptop sound test: DONE — user confirmed the APK works on a
   real Android phone (2026-12-29).
2. Optionally test Android Light Mode (screen flash and flashlight -> laptop
   camera, laptop screen flash -> phone camera) and record the phone model /
   Android version and exact results.
3. Re-run `ECHOLINK_HARDWARE_TESTS=1 python -m pytest tests/test_hardware_loopback.py`
   (with user permission) to confirm the 150/300/fallback tests with the
   tapered window.
4. GitHub Release with the APK attached: DONE (2026-12-29) — tag `v1.0.0`,
   asset `EchoLink-1.0-android-debug.apk`, permanent link:
   https://github.com/vrishteacreates/EchoLink/releases/download/v1.0.0/EchoLink-1.0-android-debug.apk

## 7. Next recommended development step

Verify the remaining hardware paths: Android Light Mode (camera + screen
flash + torch) and the Windows EXE in a two-device test. Re-run the hardware
loopback pytest file at some point. The APK is attached to GitHub Release
`v1.0.0` for a permanent download link.
