"""Tests for the audio transmitter / receiver engines using fake sound devices.

These tests run the real worker threads and the real state machine, but the
microphone / speaker are replaced by in-memory fakes so they work on any
machine (including CI without audio hardware).  A real acoustic loopback test
lives in ``test_acoustic_loopback.py``.
"""

import queue
import threading
import time

import numpy as np
import pytest

import core.audio_receiver as audio_receiver_mod
import core.audio_transmitter as audio_transmitter_mod
from core.audio_decoder import ERR_CRC
from core.audio_encoder import AudioConfig, encode_bits, encode_message
from core.audio_receiver import AudioReceiver, ReceiverError, _put_drop_oldest, analyze_block
from core.audio_transmitter import AudioTransmitter

BLOCK = 4800          # 100 ms at 48 kHz


def wait_for(predicate, timeout=8.0, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def to_blocks(samples: np.ndarray) -> list:
    """Split samples into 100 ms blocks (padding the last partial block)."""
    n = int(np.ceil(samples.size / BLOCK)) * BLOCK
    padded = np.zeros(n, dtype=np.float32)
    padded[: samples.size] = samples
    return [padded[i: i + BLOCK] for i in range(0, n, BLOCK)]


def noisy(samples, *, sigma=0.004, seed=0, level=0.8):
    """Apply a gain, add background noise and short quiet padding at both ends."""
    rng = np.random.default_rng(seed)
    lead = rng.normal(0.0, sigma, int(1.0 * 48000)).astype(np.float32)
    x = (samples * level).astype(np.float32)
    body = x + rng.normal(0.0, sigma, x.size).astype(np.float32)
    tail = rng.normal(0.0, sigma, int(1.5 * 48000)).astype(np.float32)
    return np.concatenate([lead, body, tail])


def make_receiver(monkeypatch, feeder, *, feed_speed=0.0):
    """Build an AudioReceiver whose microphone stream is replaced by ``feeder``.

    ``feeder(queue)`` runs in a thread started by the fake stream and pushes
    blocks into the queue.  Returns (receiver, events, thread_holder).
    """
    events = {"states": [], "messages": [], "errors": [], "levels": [], "waves": []}
    rx = AudioReceiver(
        on_state=lambda s: events["states"].append(s),
        on_level=lambda db: events["levels"].append(db),
        on_waveform=lambda w, db: events["waves"].append((w, db)),
        on_message=lambda r: events["messages"].append(r),
        on_error=lambda e: events["errors"].append(e),
    )
    threads = []

    class FakeStream:
        def __init__(self, q):
            self.q = q
            self.closed = False

            def run():
                try:
                    feeder(q)
                except Exception as exc:  # pragma: no cover - test helper failure
                    events["feeder_error"] = exc

            self.thread = threading.Thread(target=run, daemon=True)
            self.thread.start()
            threads.append(self.thread)

        def stop(self):
            self.closed = True

        def close(self):
            self.closed = True

    def fake_open(q, block_size):
        assert block_size == BLOCK
        return FakeStream(q)

    monkeypatch.setattr(rx, "_open_stream", fake_open)
    rx._test_threads = threads
    return rx, events


def stop_receiver(rx):
    rx.stop()
    if wait_for(lambda: not rx.is_running, timeout=5.0):
        pass
    for t in getattr(rx, "_test_threads", []):
        t.join(timeout=2.0)


# --------------------------------------------------------------------------- receiver
def test_receiver_receives_message_over_noisy_simulated_microphone(monkeypatch):
    cfg = AudioConfig(bit_rate=600)                # fastest rate keeps the test quick
    encoded = encode_message("Hello receiver! 42 ✓", cfg)
    blocks = to_blocks(noisy(encoded.samples, seed=1))

    def feeder(q):
        for b in blocks:
            _put_drop_oldest(q, b)
            time.sleep(0.001)

    rx, ev = make_receiver(monkeypatch, feeder)
    assert rx.start(config=cfg, sensitivity="normal") is True
    assert wait_for(lambda: len(ev["messages"]) >= 1, timeout=10.0), ev

    result = ev["messages"][0]
    assert result.ok and result.text == "Hello receiver! 42 ✓"
    assert "listening" in ev["states"]
    assert "receiving" in ev["states"]
    # Depending on timing the frame is decoded either while audio is still
    # arriving ("decoding" before the quiet tail) or when the capture ends;
    # either way the receiver returns to "listening" without reporting an error.
    assert ev["states"][-1] == "listening"
    assert ev["errors"] == []
    assert ev["levels"] and ev["waves"] and len(ev["waves"][0][0]) == 64
    stop_receiver(rx)
    assert ev["states"][-1] == "idle"
    assert rx.is_running is False


def test_receiver_can_receive_two_messages_in_a_row(monkeypatch):
    cfg = AudioConfig(bit_rate=600)
    first = encode_message("First message", cfg)
    second = encode_message("Second message", cfg)
    rng = np.random.default_rng(2)
    gap = rng.normal(0.0, 0.004, int(1.6 * 48000)).astype(np.float32)
    combined = np.concatenate([noisy(first.samples, seed=2), gap, noisy(second.samples, seed=3)])
    blocks = to_blocks(combined)

    def feeder(q):
        for b in blocks:
            _put_drop_oldest(q, b)
            time.sleep(0.001)

    rx, ev = make_receiver(monkeypatch, feeder)
    assert rx.start(config=cfg)
    assert wait_for(lambda: len(ev["messages"]) >= 2, timeout=12.0), (ev["messages"], ev["errors"])
    assert [m.text for m in ev["messages"]] == ["First message", "Second message"]
    assert ev["errors"] == []
    stop_receiver(rx)


def test_receiver_reports_corrupted_transmission_and_keeps_listening(monkeypatch):
    cfg = AudioConfig(bit_rate=600)
    encoded = encode_message("Corrupt me if you can", cfg)
    bits = encoded.bits.copy()
    bits[40 + 20] = ~bits[40 + 20]               # flip one payload bit -> CRC error
    corrupted = encode_bits(bits, cfg)
    blocks = to_blocks(noisy(corrupted, seed=4))

    def feeder(q):
        for b in blocks:
            _put_drop_oldest(q, b)
            time.sleep(0.001)

    rx, ev = make_receiver(monkeypatch, feeder)
    assert rx.start(config=cfg)
    assert wait_for(lambda: len(ev["errors"]) >= 1, timeout=10.0), ev
    err = ev["errors"][0]
    assert isinstance(err, ReceiverError)
    assert str(err) and "CRC" in err.message
    assert err.code == ERR_CRC
    assert ev["messages"] == []
    assert wait_for(lambda: "listening" in ev["states"] and ev["states"][-1] == "listening", timeout=3.0)
    stop_receiver(rx)
    assert ev["states"][-1] == "idle"


def test_receiver_falls_back_to_other_bit_rate_when_enabled(monkeypatch):
    sender_cfg = AudioConfig(bit_rate=600)
    receiver_cfg = AudioConfig(bit_rate=300)
    encoded = encode_message("Wrong speed setting", sender_cfg)
    blocks = to_blocks(noisy(encoded.samples, seed=5))

    def feeder(q):
        for b in blocks:
            _put_drop_oldest(q, b)
            time.sleep(0.001)

    rx, ev = make_receiver(monkeypatch, feeder)
    assert rx.start(config=receiver_cfg, try_other_rates=True)
    assert wait_for(lambda: len(ev["messages"]) >= 1, timeout=10.0), ev
    assert ev["messages"][0].text == "Wrong speed setting"
    assert ev["messages"][0].bit_rate == 600
    stop_receiver(rx)


def test_receiver_does_not_try_other_rates_when_disabled(monkeypatch):
    encoded = encode_message("Wrong speed setting", AudioConfig(bit_rate=600))
    blocks = to_blocks(noisy(encoded.samples, seed=6))

    def feeder(q):
        for b in blocks:
            _put_drop_oldest(q, b)
            time.sleep(0.001)

    rx, ev = make_receiver(monkeypatch, feeder)
    assert rx.start(config=AudioConfig(bit_rate=300), try_other_rates=False)
    assert wait_for(lambda: len(ev["errors"]) >= 1, timeout=10.0), ev
    assert ev["messages"] == []
    assert ev["errors"][0].code != ""
    stop_receiver(rx)


def test_receiver_ignores_pure_noise(monkeypatch):
    rng = np.random.default_rng(7)
    blocks = to_blocks(rng.normal(0.0, 0.003, BLOCK * 15).astype(np.float32))

    def feeder(q):
        for b in blocks:
            _put_drop_oldest(q, b)
            time.sleep(0.001)

    rx, ev = make_receiver(monkeypatch, feeder)
    assert rx.start(config=AudioConfig(bit_rate=600))
    assert wait_for(lambda: len(ev["levels"]) >= 15, timeout=5.0)
    time.sleep(0.2)
    assert ev["messages"] == [] and ev["errors"] == []
    assert "receiving" not in ev["states"]
    stop_receiver(rx)


def test_receiver_start_stop_is_idempotent_and_second_start_refused(monkeypatch):
    def feeder(q):
        for _ in range(10):
            _put_drop_oldest(q, np.zeros(BLOCK, dtype=np.float32))
            time.sleep(0.01)

    rx, ev = make_receiver(monkeypatch, feeder)
    assert rx.start(config=AudioConfig(bit_rate=600)) is True
    assert rx.start(config=AudioConfig(bit_rate=600)) is False     # already listening
    assert wait_for(lambda: "listening" in ev["states"], timeout=3.0)
    stop_receiver(rx)
    assert not rx.is_running
    # Starting again after a stop works.
    rx2, ev2 = make_receiver(monkeypatch, feeder)
    assert rx2.start(config=AudioConfig(bit_rate=600)) is True
    stop_receiver(rx2)


def test_receiver_reports_device_open_failure(monkeypatch):
    rx = AudioReceiver()

    def broken_open(q, block_size):
        raise RuntimeError("No microphone was found. Connect a microphone.")

    monkeypatch.setattr(rx, "_open_stream", broken_open)
    states, errors = [], []
    assert rx.start(on_state=states.append, on_error=errors.append) is True
    assert wait_for(lambda: len(errors) == 1, timeout=3.0)
    assert "No microphone" in errors[0].message and errors[0].code == "device"
    assert wait_for(lambda: states and states[-1] == "idle", timeout=3.0)
    assert not rx.is_running


def test_receiver_reports_missing_sounddevice_clearly(monkeypatch):
    rx = AudioReceiver()
    monkeypatch.setattr(audio_receiver_mod, "sounddevice_module", lambda: None)
    monkeypatch.setattr(audio_receiver_mod, "is_android", lambda: False)
    errors = []
    assert rx.start(on_error=errors.append)
    assert wait_for(lambda: len(errors) == 1, timeout=3.0)
    assert "sounddevice" in errors[0].message and "pip install" in errors[0].message
    assert not rx.is_running


def test_analyze_block_rms_and_waveform():
    t = np.arange(BLOCK) / 48000.0
    sine = np.sin(2 * np.pi * 1000 * t).astype(np.float32)
    db, wave = analyze_block(sine)
    assert db == pytest.approx(-3.01, abs=0.05)
    assert len(wave) == 64
    assert max(abs(v) for v in wave) == pytest.approx(1.0, abs=1e-3)
    db0, wave0 = analyze_block(np.zeros(BLOCK, dtype=np.float32))
    assert db0 < -170 and wave0 == [0.0] * 64
    dbq, waveq = analyze_block(np.array([], dtype=np.float32))
    assert dbq < -170 and len(waveq) == 64


def test_put_drop_oldest():
    q = queue.Queue(maxsize=2)
    _put_drop_oldest(q, np.array([1]))
    _put_drop_oldest(q, np.array([2]))
    _put_drop_oldest(q, np.array([3]))
    assert q.qsize() == 2
    assert q.get_nowait().tolist() == [2] and q.get_nowait().tolist() == [3]


# --------------------------------------------------------------------------- transmitter
class FakeOutputStream:
    """Stand-in for a blocking-write ``sounddevice.OutputStream``."""

    def __init__(self, fake, samplerate, channels, dtype, device, latency):
        self.fake = fake
        self.samplerate = int(samplerate)
        self.channels = int(channels)
        self.dtype = dtype
        self.device = device
        self.latency = latency
        self.started = False
        self.stopped = False
        self.aborted = False
        self.closed = False
        self.chunks = []

    def start(self):
        if self.device in self.fake.fail_devices:
            raise RuntimeError("Error opening OutputStream: Device unavailable")
        self.started = True

    def write(self, data):
        assert self.started and not self.closed and not self.aborted
        data = np.asarray(data)
        assert data.dtype == np.float32 and data.ndim == 1
        # Emulate playing at real-time speed (optionally sped up for tests).
        delay = data.size / float(self.samplerate) * self.fake.time_scale
        if delay > 0:
            time.sleep(delay)
        self.chunks.append(data.copy())
        return None

    def stop(self):
        self.stopped = True

    def abort(self):
        self.aborted = True

    def close(self):
        self.closed = True

    @property
    def data(self):
        return np.concatenate(self.chunks) if self.chunks else np.zeros(0, dtype=np.float32)


class FakeSoundDevice:
    """Minimal stand-in for python-sounddevice used by AudioTransmitter."""

    def __init__(self, time_scale=0.02, fail_devices=()):
        self.time_scale = time_scale
        self.fail_devices = set(fail_devices)
        self.streams = []

    def OutputStream(self, samplerate, channels, dtype, device=None, latency=None):
        stream = FakeOutputStream(self, samplerate, channels, dtype, device, latency)
        self.streams.append(stream)
        return stream


def install_fake_sounddevice(monkeypatch, fake, resolved_device=3):
    monkeypatch.setattr(audio_transmitter_mod, "sounddevice_module", lambda: fake)
    monkeypatch.setattr(audio_transmitter_mod, "is_android", lambda: False)
    monkeypatch.setattr(audio_transmitter_mod, "resolve_device", lambda selector, kind="input": resolved_device)


def test_transmitter_plays_scaled_waveform_and_reports_progress(monkeypatch):
    fake = FakeSoundDevice()
    install_fake_sounddevice(monkeypatch, fake)

    tx = AudioTransmitter()
    events = {"start": [], "signal": [], "progress": [], "done": [], "error": []}
    assert tx.transmit(
        "Transmit me 123",
        config=AudioConfig(bit_rate=600),
        volume=0.5,
        on_start=events["start"].append,
        on_signal=lambda s, e: events["signal"].append((s, e)),
        on_progress=events["progress"].append,
        on_done=lambda e, c: events["done"].append((e, c)),
        on_error=events["error"].append,
    ) is True
    assert wait_for(lambda: len(events["done"]) == 1, timeout=5.0), events
    encoded, cancelled = events["done"][0]
    assert encoded.text == "Transmit me 123" and cancelled is False
    assert events["error"] == []
    assert events["start"] == [encoded]
    assert len(events["signal"]) == 1 and events["signal"][0][1] is encoded
    assert events["progress"] and events["progress"][-1] == 1.0
    assert all(0.0 <= p <= 1.0 for p in events["progress"])
    # One mono float32 stream was opened on the resolved device and drained.
    assert len(fake.streams) == 1
    stream = fake.streams[0]
    assert stream.samplerate == 48000 and stream.channels == 1
    assert stream.dtype == "float32" and stream.device == 3 and stream.latency == "high"
    assert stream.started and stream.stopped and stream.closed
    assert stream.aborted is False
    # The transmitted samples are the encoded waveform scaled by the volume,
    # written in several chunks that together equal the whole signal.
    assert len(stream.chunks) > 1
    assert stream.data.dtype == np.float32
    np.testing.assert_allclose(stream.data, encoded.samples * 0.5, atol=1e-6)
    assert np.max(np.abs(stream.data)) == pytest.approx(0.475, abs=1e-3)
    assert tx.is_busy is False


def test_transmitter_volume_is_safely_clamped(monkeypatch):
    fake = FakeSoundDevice()
    install_fake_sounddevice(monkeypatch, fake)
    done = []
    tx = AudioTransmitter()
    assert tx.transmit("Loud", config=AudioConfig(bit_rate=600), volume=5.0, on_done=lambda e, c: done.append(e))
    assert wait_for(lambda: len(done) == 1, timeout=5.0)
    assert np.max(np.abs(fake.streams[0].data)) == pytest.approx(0.95 * 0.92, abs=2e-3)


def test_transmitter_stop_cancels_playback(monkeypatch):
    fake = FakeSoundDevice(time_scale=1.0)               # real-time chunks (50 ms each)
    install_fake_sounddevice(monkeypatch, fake)
    started = threading.Event()
    done = []
    tx = AudioTransmitter()
    assert tx.transmit("Long message to cancel", config=AudioConfig(bit_rate=300),
                       on_start=lambda e: started.set(), on_done=lambda e, c: done.append((e, c)))
    assert started.wait(3.0)
    assert tx.is_busy is True
    assert tx.transmit("Another") is False              # busy -> refused
    assert wait_for(lambda: fake.streams and len(fake.streams[0].chunks) >= 1, timeout=2.0)
    tx.stop()
    assert wait_for(lambda: len(done) == 1, timeout=3.0)
    assert done[0][1] is True                            # cancelled flag
    stream = fake.streams[0]
    assert stream.aborted is True and stream.closed is True
    assert stream.stopped is False
    # Playback stopped long before the whole message was written.
    assert stream.data.size < len(done[0][0].samples)
    assert tx.is_busy is False


def test_transmitter_automatic_output_falls_back_to_default_device(monkeypatch):
    fake = FakeSoundDevice(fail_devices={3})
    install_fake_sounddevice(monkeypatch, fake, resolved_device=3)
    done, errors = [], []
    tx = AudioTransmitter()
    assert tx.transmit("Fallback ok", config=AudioConfig(bit_rate=600), output_device="", on_done=lambda e, c: done.append(e),
                       on_error=errors.append)
    assert wait_for(lambda: len(done) == 1 or errors, timeout=5.0), errors
    assert errors == []
    assert [s.device for s in fake.streams] == [3, None]
    assert fake.streams[0].started is False and fake.streams[1].started is True


def test_transmitter_explicit_output_does_not_fall_back(monkeypatch):
    fake = FakeSoundDevice(fail_devices={3})
    install_fake_sounddevice(monkeypatch, fake, resolved_device=3)
    errors, done = [], []
    tx = AudioTransmitter()
    assert tx.transmit("Hello", config=AudioConfig(bit_rate=600), output_device="USB card", on_error=errors.append,
                       on_done=lambda e, c: done.append(e))
    assert wait_for(lambda: len(errors) == 1, timeout=3.0)
    assert len(fake.streams) == 1 and done == []


def test_transmitter_reports_encode_errors(monkeypatch):
    fake = FakeSoundDevice()
    install_fake_sounddevice(monkeypatch, fake)
    errors, done = [], []
    tx = AudioTransmitter()
    assert tx.transmit("", on_error=errors.append, on_done=lambda e, c: done.append(e))
    assert wait_for(lambda: len(errors) == 1, timeout=3.0)
    assert "Type a message" in errors[0]
    assert done == [] and fake.streams == []
    # The failed transmission released the transmitter, so the next one works.
    assert tx.transmit("Ok", config=AudioConfig(bit_rate=600), on_done=lambda e, c: done.append(e)) is True
    assert wait_for(lambda: len(done) == 1, timeout=5.0)


def test_transmitter_reports_playback_error_in_plain_language(monkeypatch):
    fake = FakeSoundDevice(fail_devices={3, None})
    install_fake_sounddevice(monkeypatch, fake, resolved_device=3)
    errors, done = [], []
    tx = AudioTransmitter()
    assert tx.transmit("Hello", config=AudioConfig(bit_rate=600), on_error=errors.append,
                       on_done=lambda e, c: done.append(e))
    assert wait_for(lambda: len(errors) == 1, timeout=3.0)
    assert "speaker is unavailable" in errors[0].lower() and "Settings" in errors[0]
    assert done == []


def test_transmitter_reports_missing_sounddevice(monkeypatch):
    monkeypatch.setattr(audio_transmitter_mod, "sounddevice_module", lambda: None)
    monkeypatch.setattr(audio_transmitter_mod, "is_android", lambda: False)
    errors = []
    tx = AudioTransmitter()
    assert tx.transmit("Hello", config=AudioConfig(bit_rate=600), on_error=errors.append)
    assert wait_for(lambda: len(errors) == 1, timeout=3.0)
    assert "sounddevice" in errors[0] and "pip install" in errors[0]
