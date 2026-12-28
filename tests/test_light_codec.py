"""Unit tests for the light (screen-flash / camera) encoder and decoder."""

import numpy as np
import pytest

import core.light_decoder as light_decoder
from core import protocol
from core.light_decoder import LightDecoder
from core.light_encoder import (
    MAX_LIGHT_PAYLOAD,
    LightConfig,
    encode_message,
    estimate_duration_s,
    stuff_bits,
    unstuff_bits,
)
from sim_utils import simulate_camera

MESSAGES = [
    "Good Morning",
    "Light mode! 12345",
    "Café ☕ résumé",
    "🚀 emoji ✓",
    "A",
]


def _series(text, cell_ms=80, fps=30.0, seed=0, rx_cell_ms=None, **sim_kwargs):
    cfg = LightConfig(cell_ms=cell_ms)
    encoded = encode_message(text, cfg)
    times, values = simulate_camera(
        encoded.cells, cfg.cell_s, cfg.lead_s, cfg.tail_s, fps=fps, rng=np.random.default_rng(seed), **sim_kwargs
    )
    rx_cfg = LightConfig(cell_ms=rx_cell_ms or cell_ms)
    return LightDecoder(rx_cfg).decode(times, values)


# ---------------------------------------------------------------------------
# Encoding / stuffing
# ---------------------------------------------------------------------------
def test_encoded_cell_structure():
    cfg = LightConfig(cell_ms=80)
    encoded = encode_message("Hi", cfg)
    n_data_bits = (2 + 2 + 2 + 2) * 8     # sync + length + payload + crc
    assert encoded.preamble_cells == 16
    assert encoded.cells[:16].tolist() == [1, 0] * 8
    assert encoded.data_bits == n_data_bits
    assert encoded.stuffed_bits >= n_data_bits
    assert encoded.total_cells == 16 + encoded.stuffed_bits
    assert encoded.duration_s == pytest.approx(0.8 + encoded.total_cells * 0.08 + 0.6)
    assert encoded.cell_start_time(0) == pytest.approx(0.8)


def test_bit_stuffing_bounds_runs():
    rng = np.random.default_rng(42)
    for _ in range(20):
        data = rng.integers(0, 2, 400).astype(bool)
        stuffed = stuff_bits(data, 4)
        runs = np.diff(np.concatenate(([0], np.flatnonzero(np.diff(stuffed.astype(int)) != 0) + 1, [stuffed.size])))
        assert runs.max() <= 4
        restored, ok, consumed = unstuff_bits(stuffed, 4)
        assert ok and consumed == stuffed.size
        assert np.array_equal(restored, data)


def test_all_zero_and_all_one_bytes_are_stuffed():
    data = np.zeros(80, dtype=bool)                       # 20 groups of four 0s
    stuffed = stuff_bits(data, 4)
    assert np.array_equal(stuffed, np.tile([0, 0, 0, 0, 1], 20))
    restored, ok, _ = unstuff_bits(stuffed, 4)
    assert ok and np.array_equal(restored, data)
    ones = np.ones(17, dtype=bool)                        # run crosses a byte boundary
    stuffed_ones = stuff_bits(ones, 4)
    assert stuffed_ones.tolist() == [1, 1, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1, 1, 1, 0, 1]
    restored, ok, _ = unstuff_bits(stuffed_ones, 4)
    assert ok and np.array_equal(restored, ones)


def test_unstuff_detects_missing_stuff_bit():
    bad = np.array([1, 1, 1, 1, 1, 0], dtype=bool)   # five equal bits is illegal
    _, ok, _ = unstuff_bits(bad, 4)
    assert not ok


def test_unstuff_max_data_bits_stops_before_dark_tail():
    data = np.array([0, 0, 0, 0, 1], dtype=bool)     # a stuff bit is inserted after 0000
    stuffed = stuff_bits(data, 4)
    assert stuffed.tolist() == [0, 0, 0, 0, 1, 1]
    # Suppose the frame only needs the first 3 bits; what follows must not matter.
    stream = np.concatenate([stuffed, np.zeros(10, dtype=bool)])
    out, ok, consumed = unstuff_bits(stream, 4, max_data_bits=3)
    assert ok and out.tolist() == [0, 0, 0] and consumed == 3


def test_light_payload_limits():
    with pytest.raises(ValueError):
        encode_message("")
    with pytest.raises(ValueError, match="Light mode is slow"):
        encode_message("x" * (MAX_LIGHT_PAYLOAD + 1))
    # Exactly at the limit is allowed (ASCII).
    assert encode_message("x" * MAX_LIGHT_PAYLOAD).stuffed_bits > 0


def test_duration_estimate_is_a_safe_upper_bound():
    # The estimate assumes the worst case for bit-stuffing, so it is never
    # shorter than the real transmission but stays within ~25 % of it.
    cfg = LightConfig()
    for text in ("A", "Good Morning", "Hello, EchoLink! 12345", "x" * 120):
        encoded = encode_message(text, cfg)
        estimate = estimate_duration_s(len(text.encode("utf-8")), cfg)
        assert encoded.duration_s <= estimate + 1e-9
        assert estimate <= encoded.duration_s * 1.25 + cfg.cell_s * 2


# ---------------------------------------------------------------------------
# Decoding through a simulated camera
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("message", MESSAGES)
@pytest.mark.parametrize("fps", [30.0, 60.0])
def test_roundtrip_simulated_camera(message, fps):
    result = _series(message, fps=fps, seed=7)
    assert result.ok, result.error_message
    assert result.text == message
    assert result.payload == message.encode("utf-8")
    assert result.cell_s == pytest.approx(0.08, rel=0.01)
    assert result.confidence > 0.4


@pytest.mark.parametrize("cell_ms", [60, 80, 100, 120, 150])
def test_all_cell_durations(cell_ms):
    result = _series("Hello, World! 12345", cell_ms=cell_ms, seed=cell_ms)
    assert result.ok, result.error_message
    assert result.text == "Hello, World! 12345"
    assert result.cell_s == pytest.approx(cell_ms / 1000.0, rel=0.02)


def test_24_fps_camera_still_works():
    result = _series("Slow camera", fps=24.0, seed=3)
    assert result.ok and result.text == "Slow camera"


def test_receiver_cell_setting_may_differ_slightly():
    # Sender uses 80 ms, receiver is configured for 90 ms; the multiplier
    # search must still find the frame.
    result = _series("Mismatch ok", cell_ms=80, rx_cell_ms=90, seed=1)
    assert result.ok and result.text == "Mismatch ok"
    result = _series("Mismatch ok", cell_ms=90, rx_cell_ms=80, seed=2)
    assert result.ok and result.text == "Mismatch ok"


def test_jitter_noise_ambient_drift_and_auto_exposure():
    result = _series(
        "Noisy room 123",
        fps=30.0,
        seed=11,
        jitter_s=0.010,
        noise_std=6.0,
        ambient=35.0,
        ambient_drift=18.0,
        auto_exposure_tau_s=0.3,
    )
    assert result.ok, result.error_message
    assert result.text == "Noisy room 123"


def test_low_contrast_screen():
    result = _series("Dim screen", seed=4, bright_level=110, dark_level=40, ambient=10, noise_std=1.5)
    assert result.ok and result.text == "Dim screen"


def test_long_message_roundtrip():
    text = "The quick brown fox jumps over the lazy dog. " * 2
    result = _series(text, seed=5)
    assert result.ok, result.error_message
    assert result.text == text


def test_single_byte_message():
    result = _series("A", seed=6)
    assert result.ok and result.text == "A"


def test_corrupted_cells_are_detected():
    cfg = LightConfig(cell_ms=80)
    encoded = encode_message("Corruption check", cfg)
    # Flip a payload cell that is not part of a 4-bit run (cell 48 is inside the payload).
    cells = encoded.cells.copy()
    cells[48] = ~cells[48]
    times, values = simulate_camera(cells, cfg.cell_s, cfg.lead_s, cfg.tail_s, fps=30, rng=np.random.default_rng(8))
    result = LightDecoder(cfg).decode(times, values)
    assert not result.ok
    assert result.modulation_seen
    assert result.error_code in (light_decoder.ERR_CRC, light_decoder.ERR_FRAMING, light_decoder.ERR_ENCODING)
    assert result.error_message


def test_missing_tail_is_not_reported_as_a_message():
    cfg = LightConfig(cell_ms=80)
    encoded = encode_message("Cut off transmission", cfg)
    keep = int(encoded.total_cells * 0.6)
    times, values = simulate_camera(encoded.cells[:keep], cfg.cell_s, cfg.lead_s, cfg.tail_s, fps=30, rng=np.random.default_rng(9))
    result = LightDecoder(cfg).decode(times, values)
    assert not result.ok
    assert result.error_code != ""


def test_dark_and_noisy_series_do_not_decode():
    cfg = LightConfig()
    rng = np.random.default_rng(0)
    times = np.arange(0, 6, 1 / 30.0)
    for values in (np.full(times.size, 120.0), 120 + rng.normal(0, 1.5, times.size)):
        result = LightDecoder(cfg).decode(times, values)
        assert not result.ok
        assert result.error_code == light_decoder.ERR_NO_SIGNAL


def test_short_or_empty_inputs():
    cfg = LightConfig()
    assert not LightDecoder(cfg).decode([], []).ok
    assert not LightDecoder(cfg).decode([0, 0.1, 0.2], [10, 200, 10]).ok
    # Non-finite values and duplicate timestamps are tolerated.
    times = np.array([0.0, 0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6])
    values = np.array([10.0, np.nan, 200.0, np.inf, 10.0, 200.0, 10.0, 200.0])
    result = LightDecoder(cfg).decode(times, values)
    assert not result.ok


def test_pure_numpy_fallback_without_scipy(monkeypatch):
    monkeypatch.setattr(light_decoder, "HAVE_SCIPY", False)
    result = _series("No SciPy light ✓", seed=12)
    assert result.ok and result.text == "No SciPy light ✓"


def test_unsorted_timestamps_are_sorted():
    cfg = LightConfig(cell_ms=80)
    encoded = encode_message("Order test", cfg)
    times, values = simulate_camera(encoded.cells, cfg.cell_s, cfg.lead_s, cfg.tail_s, fps=30, rng=np.random.default_rng(13))
    perm = np.random.default_rng(1).permutation(times.size)
    result = LightDecoder(cfg).decode(times[perm], values[perm])
    assert result.ok and result.text == "Order test"
