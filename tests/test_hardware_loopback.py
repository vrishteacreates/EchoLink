"""Real-hardware tests: speaker -> air -> microphone and real webcam frames.

These tests are skipped by default because they need a physical speaker, a
physical microphone and a room quiet enough for acoustic communication.
Enable them with::

    set ECHOLINK_HARDWARE_TESTS=1      (Windows cmd)
    $env:ECHOLINK_HARDWARE_TESTS="1"   (PowerShell)

For a reliable run set the Windows speaker volume to about 50-60 %.  If the
optional ``pycaw`` package is installed the test raises the default speaker
volume to 60 % for its duration and restores the old value afterwards.

The audio test uses exactly the same classes as the application
(``AudioTransmitter`` / ``AudioReceiver``), so it exercises the real worker
threads, the real sound-device code and the physical acoustic path.

The two acoustic tests use the 150 and 300 bit/s modes, the ones EchoLink
recommends for room acoustics.  The 600 bit/s "Fast" mode is exercised by the
simulated tests; over a loudspeaker -> microphone path in a normal room its
symbols are short enough that echoes cause about one bit error per message on
typical laptop audio, so it is documented as best-effort only (see README).
"""

import os
import threading
import time

import numpy as np
import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("ECHOLINK_HARDWARE_TESTS") != "1",
    reason="Hardware test: set ECHOLINK_HARDWARE_TESTS=1 to run with real speaker, microphone and camera",
)


def wait_for(predicate, timeout, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


@pytest.fixture
def speaker_at_60_percent():
    """Temporarily raise the Windows speaker volume so the test is repeatable."""
    try:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import pycaw.pycaw as pycaw
            endpoint = pycaw.AudioUtilities.GetSpeakers().EndpointVolume
            old = endpoint.GetMasterVolumeLevelScalar()
            endpoint.SetMasterVolumeLevelScalar(0.60, None)
            time.sleep(0.4)
    except Exception:
        yield                                    # no pycaw: use the current volume
        return
    try:
        yield
    finally:
        try:
            endpoint.SetMasterVolumeLevelScalar(old, None)
        except Exception:
            pass


@pytest.mark.parametrize("bit_rate", [150, 300])
def test_acoustic_loopback_speaker_to_microphone(speaker_at_60_percent, bit_rate):
    from core.audio_encoder import AudioConfig
    from core.audio_receiver import AudioReceiver
    from core.audio_transmitter import AudioTransmitter

    text = f"EchoLink acoustic {bit_rate} ✓ 12345"
    cfg = AudioConfig(bit_rate=bit_rate)
    states, messages, errors = [], [], []
    rx = AudioReceiver(
        on_state=states.append,
        on_message=messages.append,
        on_error=errors.append,
    )
    tx = AudioTransmitter()
    done = []

    assert rx.start(config=cfg, input_device="", sensitivity="normal", try_other_rates=True) is True
    try:
        assert wait_for(lambda: "listening" in states, 8.0), f"Receiver never started listening: {states} {errors}"
        time.sleep(1.2)                          # let the audio streams settle (mic warm-up)
        assert tx.transmit(
            text, config=cfg, volume=0.70, output_device="",
            on_done=lambda e, cancelled: done.append((e, cancelled)),
            on_error=lambda e: errors.append(e),
        ) is True
        assert wait_for(lambda: len(done) == 1, 25.0), "Playback did not finish"
        assert wait_for(lambda: len(messages) >= 1 or len(errors) >= 1, 12.0), (
            "No decode and no error after the transmission ended (is the speaker muted or too quiet?)"
        )
    finally:
        rx.stop()
        tx.stop()
        wait_for(lambda: not rx.is_running, 5.0)

    assert done[0][1] is False                   # not cancelled
    assert errors == [], f"Receiver reported errors: {errors}"
    assert len(messages) == 1, f"Expected exactly one decoded message, got {messages}"
    result = messages[0]
    assert result.ok and result.text == text
    assert result.bit_rate == bit_rate
    assert result.confidence > 0.5
    assert "receiving" in states and states[-1] == "idle"


def test_acoustic_loopback_with_different_receiver_rate_uses_fallback(speaker_at_60_percent):
    """Sender and receiver disagree on speed; the fallback must still recover the text."""
    from core.audio_encoder import AudioConfig
    from core.audio_receiver import AudioReceiver
    from core.audio_transmitter import AudioTransmitter

    text = "Fallback 300 to 150 ✓"
    states, messages, errors = [], [], []
    rx = AudioReceiver(on_state=states.append, on_message=messages.append, on_error=errors.append)
    tx = AudioTransmitter()
    done = []
    # Receiver starts in the slow 150 bit/s mode while the sender uses 300 bit/s.
    assert rx.start(config=AudioConfig(bit_rate=150), sensitivity="normal", try_other_rates=True)
    try:
        assert wait_for(lambda: "listening" in states, 8.0), (states, errors)
        time.sleep(1.2)
        assert tx.transmit(text, config=AudioConfig(bit_rate=300), volume=0.70, output_device="",
                           on_done=lambda e, c: done.append(c), on_error=errors.append)
        assert wait_for(lambda: len(done) == 1, 20.0), errors
        assert wait_for(lambda: len(messages) >= 1 or len(errors) >= 1, 12.0), states
    finally:
        rx.stop()
        tx.stop()
        wait_for(lambda: not rx.is_running, 5.0)
    assert errors == []
    assert len(messages) == 1 and messages[0].text == text and messages[0].bit_rate == 300


def test_real_camera_delivers_rgb_frames():
    """OpenCV camera on this computer returns real RGB frames at a usable rate."""
    from core.camera_source import CameraError, OpenCVCamera

    cam = OpenCVCamera(0)
    try:
        cam.open()
    except CameraError as exc:
        pytest.skip(f"No usable camera on this machine: {exc}")
    frames = []
    try:
        start = time.monotonic()
        while time.monotonic() - start < 2.5 and len(frames) < 20:
            frame = cam.read()
            if frame is not None:
                frames.append(frame)
            else:
                time.sleep(0.01)
        elapsed = time.monotonic() - start
    finally:
        cam.close()
    assert len(frames) >= 5, "Camera opened but delivered almost no frames"
    first = frames[0]
    assert first.dtype == np.uint8 and first.ndim == 3 and first.shape[2] == 3
    assert first.shape[0] >= 120 and first.shape[1] >= 160
    fps = len(frames) / max(elapsed, 1e-6)
    assert fps >= 5.0, f"Camera frame rate too low for light reception: {fps:.1f} fps"
