"""Tests for the light transmitter timing engine and camera receiver loop.

A virtual clock and synthetic camera frames are used so the tests run in a
fraction of a second while exercising the real worker threads.  The brightness
series fed to the receiver come from the same camera simulator as the codec
tests (30 fps, jitter, auto-exposure, ambient drift).
"""

import threading
import time

import numpy as np
import pytest

import core.light_receiver as light_receiver_mod
import core.light_transmitter as light_transmitter_mod
from core.camera_source import CameraError
from core.errors import ReceiverError
from core.light_decoder import LightDecoder
from core.light_encoder import LightConfig, encode_message
from core.light_receiver import LightReceiver
from core.light_transmitter import LightTransmitter
from sim_utils import simulate_camera


def wait_for(predicate, timeout=8.0, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


# =========================================================================== transmitter
def _tiny_encoded():
    """A short fake transmission so timing tests finish in well under a second."""
    from core.light_encoder import EncodedLight

    cfg = LightConfig(cell_ms=60, lead_s=0.06, tail_s=0.0)
    cells = np.array([1, 0, 1, 1, 0, 0, 1, 0], dtype=bool)
    return EncodedLight(text="tiny", payload=b"tiny", cells=cells, config=cfg, preamble_cells=4,
                        data_bits=4, stuffed_bits=4, frame_bytes=b"")


def test_transmitter_flashes_cells_in_order_with_accurate_timing(monkeypatch):
    encoded = _tiny_encoded()
    monkeypatch.setattr(light_transmitter_mod, "encode_message", lambda text, cfg: encoded)

    tx = LightTransmitter()
    log = []                       # (monotonic time, bright)
    started, progress, done, errors = [], [], [], []
    t0 = time.monotonic()

    def apply(light):
        log.append((time.monotonic() - t0, light))

    ok = tx.transmit(
        "tiny", config=encoded.config, apply_light=apply,
        on_start=started.append, on_progress=progress.append,
        on_done=lambda e, c: done.append((e, c)), on_error=errors.append,
    )
    assert ok is True
    assert wait_for(lambda: len(done) == 1, timeout=5.0), errors
    assert errors == []
    assert started == [encoded]
    assert done[0] == (encoded, False) and done[0][1] is False
    assert progress and progress[-1] == 1.0
    assert all(0.0 < p <= 1.0 for p in progress)

    # apply_light: initial dark, then one call per cell, then a final dark call.
    lights = [light for _, light in log]
    assert lights[0] is False
    assert lights[1:1 + encoded.total_cells] == encoded.cells.tolist()
    assert lights[-1] is False
    assert tx.is_bright is False and tx.is_busy is False

    # The first bright cell starts after lead_s and cells advance every cell_s.
    t_first = log[1][0]
    assert t_first == pytest.approx(encoded.config.lead_s, abs=0.04)
    gaps = np.diff([t for t, _ in log[1:1 + encoded.total_cells]])
    total = log[encoded.total_cells][0] - t_first
    expected = (encoded.total_cells - 1) * encoded.config.cell_s
    assert total == pytest.approx(expected, abs=0.04)
    assert np.all(gaps > 0.02)


def test_transmitter_stop_aborts_and_restores_dark(monkeypatch):
    # A real encoding with the shortest allowed cell is used, then stopped at once.
    tx = LightTransmitter()
    started = threading.Event()
    done, lights = [], []
    assert tx.transmit(
        "Stop me", config=LightConfig(cell_ms=60), apply_light=lights.append,
        on_start=lambda e: started.set(), on_done=lambda e, c: done.append((e, c)),
    )
    assert started.wait(3.0)
    assert tx.is_busy is True
    assert tx.transmit("Another one") is False       # only one transmission at a time
    tx.stop()
    assert wait_for(lambda: len(done) == 1, timeout=3.0)
    assert done[0][1] is True                        # cancelled
    assert lights[-1] is False and tx.is_bright is False
    assert tx.is_busy is False
    # After a stop a new transmission can start.
    assert tx.transmit("Again", config=LightConfig(cell_ms=60), on_start=lambda e: None,
                       on_done=lambda e, c: done.append((e, c)))
    tx.stop()
    assert wait_for(lambda: len(done) == 2, timeout=3.0)


def test_transmitter_reports_encoding_errors(monkeypatch):
    monkeypatch.setattr(light_transmitter_mod, "encode_message", lambda text, cfg: (_ for _ in ()).throw(ValueError("Message is too long")) if len(text) > 5 else None)
    tx = LightTransmitter()
    errors, done = [], []
    assert tx.transmit("too long text", on_error=errors.append, on_done=lambda e, c: done.append(e))
    assert wait_for(lambda: len(errors) == 1, timeout=3.0)
    assert errors[0] == "Message is too long" and done == []
    assert tx.is_busy is False


def test_transmitter_rejects_empty_message():
    tx = LightTransmitter()
    errors, done = [], []
    assert tx.transmit("", on_error=errors.append, on_done=lambda e, c: done.append(e))
    assert wait_for(lambda: len(errors) == 1, timeout=3.0)
    assert "Type a message" in errors[0] and done == []


def test_transmitter_callback_failure_does_not_break_timing(monkeypatch):
    encoded = _tiny_encoded()
    monkeypatch.setattr(light_transmitter_mod, "encode_message", lambda text, cfg: encoded)
    tx = LightTransmitter()
    done, lights = [], []

    def broken(_light):
        raise RuntimeError("UI already gone")

    assert tx.transmit("tiny", config=encoded.config, apply_light=broken, on_done=lambda e, c: done.append(c))
    assert wait_for(lambda: len(done) == 1, timeout=5.0)
    assert done == [False] and tx.is_busy is False


# =========================================================================== receiver
class FakeClock:
    """Virtual clock advanced by the fake camera once per frame."""

    def __init__(self, start=1000.0):
        self.t = start

    def monotonic(self):
        return self.t

    def advance(self, dt):
        self.t += dt


class FrameCamera:
    """Camera that replays a brightness series as solid grey frames."""

    def __init__(self, values, clock, fps=30.0, width=240, height=180):
        self.values = list(float(v) for v in values)
        self.clock = clock
        self.dt = 1.0 / fps
        self.width = width
        self.height = height
        self.index = 0
        self.opened = False
        self.closed = False

    def open(self):
        self.opened = True

    def read(self):
        if not self.opened or self.closed:
            return None
        if self.index < len(self.values):
            level = self.values[self.index]
        else:
            level = self.values[-1] if self.values else 0.0
        self.index += 1
        self.clock.advance(self.dt)
        v = int(np.clip(round(level), 0, 255))
        return np.full((self.height, self.width, 3), v, dtype=np.uint8)

    def close(self):
        self.closed = True


class BrokenCamera:
    def open(self):
        raise CameraError("Could not open camera 0. Make sure a webcam is connected.")

    def read(self):  # pragma: no cover - never reached
        return None

    def close(self):
        pass


class SilentCamera:
    """Opens fine but never delivers a frame."""

    def __init__(self, clock):
        self.clock = clock
        self.closed = False

    def open(self):
        pass

    def read(self):
        self.clock.advance(1 / 30.0)
        return None

    def close(self):
        self.closed = True


def _camera_series(text, cell_ms=60, fps=30.0, seed=0, corrupt=None, **sim_kwargs):
    cfg = LightConfig(cell_ms=cell_ms)
    encoded = encode_message(text, cfg)
    cells = encoded.cells.copy()
    if corrupt is not None:
        for idx in corrupt:
            cells[idx] = ~cells[idx]
    times, values = simulate_camera(cells, cfg.cell_s, cfg.lead_s, cfg.tail_s, fps=fps,
                                    rng=np.random.default_rng(seed), **sim_kwargs)
    return cfg, encoded, values


def _make_receiver(monkeypatch, camera_factory, clock):
    monkeypatch.setattr(light_receiver_mod, "time", clock)
    events = {"states": [], "messages": [], "errors": [], "previews": [], "levels": []}
    rx = LightReceiver(
        on_state=events["states"].append,
        on_level=lambda luma, contrast: events["levels"].append((luma, contrast)),
        on_preview=events["previews"].append,
        on_message=events["messages"].append,
        on_error=events["errors"].append,
    )
    return rx, events


def test_receiver_decodes_light_message_from_camera_frames(monkeypatch):
    clock = FakeClock()
    cfg, encoded, values = _camera_series("Light RX ✓ 42", seed=1)
    camera = FrameCamera(values, clock)
    rx, ev = _make_receiver(monkeypatch, lambda index: camera, clock)

    assert rx.start(camera_index=0, config=cfg, min_contrast=12.0, camera_factory=lambda i: camera) is True
    # Starting twice while running is refused.
    assert rx.start(config=cfg, camera_factory=lambda i: camera) is False
    assert wait_for(lambda: len(ev["messages"]) >= 1, timeout=10.0), (ev["states"], ev["errors"], camera.index)

    result = ev["messages"][0]
    assert result.ok and result.text == "Light RX ✓ 42"
    assert ev["errors"] == []
    assert "searching" in ev["states"] and "receiving" in ev["states"]
    assert ev["previews"] and isinstance(ev["previews"][0], np.ndarray)
    assert ev["previews"][0].ndim == 3 and ev["previews"][0].shape[2] == 3
    assert ev["levels"] and all(0.0 <= luma <= 255.0 for luma, _ in ev["levels"])

    rx.stop()
    assert wait_for(lambda: not rx.is_running, timeout=3.0)
    assert ev["states"][-1] == "idle"
    assert camera.closed is True


def test_receiver_accepts_corrupt_transmission_then_keeps_watching(monkeypatch):
    clock = FakeClock()
    # Flip one payload cell: the receiver must NOT report a message, but an error.
    cfg, encoded, values = _camera_series("Corrupt light", seed=2, corrupt=[60])
    camera = FrameCamera(values, clock)
    rx, ev = _make_receiver(monkeypatch, None, clock)

    assert rx.start(config=cfg, min_contrast=12.0, camera_factory=lambda i: camera) is True
    assert wait_for(lambda: len(ev["errors"]) >= 1, timeout=10.0), (ev["states"], ev["messages"], camera.index)
    err = ev["errors"][0]
    assert isinstance(err, ReceiverError)
    assert err.code in ("crc", "framing", "encoding", "weak")
    assert err.message and ev["messages"] == []
    # It went back to searching for the next transmission.
    assert ev["states"][-1] == "searching"

    # A clean transmission afterwards is still received (buffer was reset).
    rx.stop()
    assert wait_for(lambda: not rx.is_running, timeout=3.0)

    clock2 = FakeClock()
    cfg2, _, values2 = _camera_series("Clean again", seed=3)
    camera2 = FrameCamera(values2, clock2)
    rx2, ev2 = _make_receiver(monkeypatch, None, clock2)
    assert rx2.start(config=cfg2, min_contrast=12.0, camera_factory=lambda i: camera2) is True
    assert wait_for(lambda: len(ev2["messages"]) >= 1, timeout=10.0), (ev2["states"], ev2["errors"])
    assert ev2["messages"][0].text == "Clean again"
    rx2.stop()
    assert wait_for(lambda: not rx2.is_running, timeout=3.0)


def test_receiver_ignores_steady_scene_and_reports_no_error(monkeypatch):
    clock = FakeClock()
    values = 90.0 + np.random.default_rng(0).normal(0, 1.0, 150)
    camera = FrameCamera(values, clock)
    rx, ev = _make_receiver(monkeypatch, None, clock)
    assert rx.start(config=LightConfig(cell_ms=60), camera_factory=lambda i: camera) is True
    assert wait_for(lambda: camera.index > 140, timeout=5.0)
    assert "receiving" not in ev["states"]
    assert ev["messages"] == [] and ev["errors"] == []
    rx.stop()
    assert wait_for(lambda: not rx.is_running, timeout=3.0)
    assert ev["states"][-1] == "idle"


def test_receiver_reports_camera_open_failure(monkeypatch):
    clock = FakeClock()
    rx, ev = _make_receiver(monkeypatch, None, clock)
    broken = BrokenCamera()
    assert rx.start(config=LightConfig(cell_ms=60), camera_factory=lambda i: broken) is True
    assert wait_for(lambda: len(ev["errors"]) == 1, timeout=3.0)
    err = ev["errors"][0]
    assert isinstance(err, ReceiverError) and err.code == "camera"
    assert "Could not open camera 0" in err.message
    assert wait_for(lambda: not rx.is_running, timeout=3.0)
    assert ev["states"][-1] == "idle"


def test_receiver_reports_camera_that_stops_delivering_frames(monkeypatch):
    clock = FakeClock()
    rx, ev = _make_receiver(monkeypatch, None, clock)
    camera = SilentCamera(clock)
    assert rx.start(config=LightConfig(cell_ms=60), camera_factory=lambda i: camera) is True
    assert wait_for(lambda: len(ev["errors"]) == 1, timeout=6.0)
    err = ev["errors"][0]
    assert err.code == "camera" and "stopped delivering frames" in err.message
    assert wait_for(lambda: not rx.is_running, timeout=3.0)
    assert camera.closed is True
    assert ev["states"][-1] == "idle"
