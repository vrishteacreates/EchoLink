"""Unit tests for the FSK audio encoder and decoder (no hardware required)."""

import numpy as np
import pytest

import core.audio_decoder as audio_decoder
from core.audio_encoder import (
    AudioConfig,
    SUPPORTED_BIT_RATES,
    downsample_for_display,
    encode_message,
    estimate_duration_s,
)
from core.audio_decoder import AudioDecoder, decode_audio

MESSAGES = [
    "Good Morning",
    "Hello, EchoLink! 12345",
    "Spaces   and\ttabs\nand newlines",
    "Punctuation: ,.;:!?()[]{}<>/\\|@#$%^&*-_=+~`'\"",
    "Café ☕ → naïve résumé",
    "Emoji 🚀🔥✨ and symbols ✓ ★ ♥",
    "日本語のテスト",
    "A",
]


def _add_noise(samples: np.ndarray, snr_db: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    sig = samples.astype(np.float64)
    noise = rng.normal(0.0, 1.0, sig.size)
    p_sig = float(np.mean(sig ** 2))
    noisy = sig + noise * np.sqrt(p_sig / (10.0 ** (snr_db / 10.0)))
    return noisy.astype(np.float32)


@pytest.mark.parametrize("bit_rate", SUPPORTED_BIT_RATES)
@pytest.mark.parametrize("message", MESSAGES)
def test_roundtrip_all_rates(bit_rate, message):
    cfg = AudioConfig(bit_rate=bit_rate)
    encoded = encode_message(message, cfg)
    result = decode_audio(encoded.samples, cfg)
    assert result.ok, result.error_message
    assert result.text == message
    assert result.bit_rate == bit_rate
    assert result.payload == message.encode("utf-8")
    assert result.confidence > 0.5
    # The decoder reports the bits from preamble start to CRC end.
    assert result.frame_bits == encoded.data_bits + encoded.preamble_bits == len(encoded.bits)


def test_frame_structure_matches_protocol():
    cfg = AudioConfig()
    encoded = encode_message("Good Morning", cfg)
    assert encoded.preamble_bits == 32
    assert encoded.bits[:32].tolist() == [1, 0] * 16
    assert (len(encoded.bits) - 32) == (2 + 2 + len("Good Morning") + 2) * 8
    assert encoded.duration_s == pytest.approx(len(encoded.samples) / cfg.sample_rate)
    assert round(encoded.duration_s, 1) == round(estimate_duration_s(len("Good Morning"), cfg), 1)


def test_waveform_properties():
    encoded = encode_message("Test waveform", AudioConfig())
    samples = encoded.samples
    assert samples.dtype == np.float32
    assert np.max(np.abs(samples)) == pytest.approx(0.95, abs=1e-3)
    # Lead and trail silence
    lead = int(round(AudioConfig().lead_silence_s * 48000))
    assert np.allclose(samples[: lead - 10], 0.0)
    assert np.allclose(samples[-int(0.1 * 48000):], 0.0)


@pytest.mark.parametrize("bit_rate", SUPPORTED_BIT_RATES)
def test_silence_prefix_any_offset(bit_rate):
    cfg = AudioConfig(bit_rate=bit_rate)
    encoded = encode_message("Offset 123", cfg)
    rng = np.random.default_rng(5)
    for pad_s in (0.0, 0.037, 0.211, 0.9):
        pad = rng.normal(0.0, 0.005, int(pad_s * cfg.sample_rate)).astype(np.float32)
        result = decode_audio(np.concatenate([pad, encoded.samples]), cfg)
        assert result.ok and result.text == "Offset 123"


@pytest.mark.parametrize("bit_rate", SUPPORTED_BIT_RATES)
def test_quiet_and_loud_gain(bit_rate):
    cfg = AudioConfig(bit_rate=bit_rate)
    encoded = encode_message("Gain check 42", cfg)
    for gain in (0.02, 0.2, 2.5):
        result = decode_audio(encoded.samples * gain, cfg)
        assert result.ok and result.text == "Gain check 42", f"gain={gain}"


@pytest.mark.parametrize("snr_db", [20, 10, 5, 0, -3])
def test_noise_tolerance(snr_db):
    cfg = AudioConfig()
    encoded = encode_message("Noise resilience 123", cfg)
    noisy = _add_noise(encoded.samples, snr_db, seed=snr_db + 10)
    result = decode_audio(noisy, cfg)
    assert result.ok, f"SNR {snr_db} dB: {result.error_message}"
    assert result.text == "Noise resilience 123"


def test_dc_offset_and_hum_are_rejected():
    cfg = AudioConfig()
    encoded = encode_message("Hum rejection", cfg)
    t = np.arange(encoded.samples.size) / cfg.sample_rate
    hum = 0.25 * np.sin(2 * np.pi * 50 * t) + 0.05 * np.sin(2 * np.pi * 150 * t)
    result = decode_audio(encoded.samples.astype(np.float64) + 0.1 + hum, cfg)
    assert result.ok and result.text == "Hum rejection"


@pytest.mark.skipif(not audio_decoder.HAVE_SCIPY, reason="SciPy needed to simulate a telephone band-pass")
def test_telephone_band_channel():
    """Simulate a narrow speaker/microphone channel plus AGC-like normalisation."""
    from scipy import signal

    cfg = AudioConfig()
    encoded = encode_message("Band limited channel!", cfg)
    sos = signal.butter(4, [400, 3200], btype="bandpass", fs=cfg.sample_rate, output="sos")
    x = signal.sosfilt(sos, encoded.samples.astype(np.float64))
    x = x / np.max(np.abs(x)) * 0.4
    result = decode_audio(x, cfg)
    assert result.ok and result.text == "Band limited channel!"


def test_noise_damaged_frame_is_repaired(monkeypatch):
    """A weak bit flipped by noise fails the CRC without repair and is fixed with it."""
    cfg = AudioConfig()
    encoded = encode_message("Noise resilience 123", cfg)
    noisy = _add_noise(encoded.samples, -4, seed=4)
    # Without the repair step the same audio is reported as a CRC error ...
    monkeypatch.setattr(audio_decoder, "MAX_REPAIR_FLIPS", 0)
    plain = decode_audio(noisy, cfg)
    assert not plain.ok and plain.error_code == audio_decoder.ERR_CRC
    # ... and with the repair step the original text comes back.
    monkeypatch.setattr(audio_decoder, "MAX_REPAIR_FLIPS", 2)
    result = decode_audio(noisy, cfg)
    assert result.ok, result.error_message
    assert result.text == "Noise resilience 123"
    assert result.repaired_bits == 1


def _frame_bits(text: str = "Repair helper"):
    from core import protocol

    return protocol.bytes_to_bits(protocol.build_frame(protocol.text_to_payload(text)))


def test_repair_only_touches_the_least_reliable_bits():
    cfg = AudioConfig()
    decoder = AudioDecoder(cfg)
    bits = _frame_bits()
    rng = np.random.default_rng(7)
    margins = rng.uniform(0.6, 1.0, bits.size)
    weak = [5, 60]
    margins[weak] = (0.03, 0.08)

    # One weak, wrong bit -> one flip.
    one = bits.copy()
    one[weak[0]] = ~one[weak[0]]
    parsed, flips = decoder._repair_crc(one, margins)
    assert parsed.ok and parsed.payload == b"Repair helper" and flips == 1

    # Two weak, wrong bits -> two flips.
    two = bits.copy()
    two[weak] = ~two[weak]
    parsed, flips = decoder._repair_crc(two, margins)
    assert parsed.ok and parsed.payload == b"Repair helper" and flips == 2

    # Three weak, wrong bits are beyond the limit -> no repair.
    three = bits.copy()
    three[[5, 60, 120]] = ~three[[5, 60, 120]]
    margins3 = margins.copy()
    margins3[120] = 0.01
    assert decoder._repair_crc(three, margins3) is None

    # A strong, clear wrong bit is never flipped: it is not among the weak bits.
    reliable = margins.copy()
    reliable[weak] = (0.9, 0.95)
    reliable[20] = 1.0
    strong = bits.copy()
    strong[20] = ~strong[20]
    assert decoder._repair_crc(strong, reliable) is None


def test_repair_does_not_change_good_frames():
    cfg = AudioConfig()
    encoded = encode_message("Clean frame", cfg)
    result = decode_audio(encoded.samples, cfg)
    assert result.ok and result.text == "Clean frame"
    assert result.repaired_bits == 0


def test_corrupted_sync_is_detected():
    cfg = AudioConfig()
    encoded = encode_message("Sync test", cfg)
    bits = encoded.bits.copy()
    bits[32 + 2] = ~bits[32 + 2]
    from core.audio_encoder import encode_bits

    result = decode_audio(encode_bits(bits, cfg), cfg)
    assert not result.ok
    assert result.error_code in (audio_decoder.ERR_NO_SIGNAL, audio_decoder.ERR_FRAMING)


def test_pure_noise_and_silence_never_decode():
    cfg = AudioConfig()
    rng = np.random.default_rng(1)
    for _ in range(5):
        noise = rng.normal(0.0, 0.2, cfg.sample_rate * 3).astype(np.float32)
        result = decode_audio(noise, cfg, try_other_rates=True)
        assert not result.ok
        assert result.error_code == audio_decoder.ERR_NO_SIGNAL
    result = decode_audio(np.zeros(cfg.sample_rate * 2, dtype=np.float32), cfg)
    assert not result.ok


def test_truncated_transmission_is_rejected():
    cfg = AudioConfig()
    encoded = encode_message("This message will be cut", cfg)
    cut = encoded.samples[: int(len(encoded.samples) * 0.55)]
    result = decode_audio(cut, cfg)
    assert not result.ok
    assert result.error_code in (audio_decoder.ERR_FRAMING, audio_decoder.ERR_NO_SIGNAL, audio_decoder.ERR_TOO_SHORT, audio_decoder.ERR_CRC)


def test_empty_audio_buffer():
    result = decode_audio(np.zeros(0, dtype=np.float32), AudioConfig())
    assert not result.ok and result.error_code == audio_decoder.ERR_NO_SIGNAL


def test_clock_drift_tolerance():
    """Receiver clock off by +/-0.1 % (1000 ppm) must still decode."""
    cfg = AudioConfig()
    encoded = encode_message("Clock drift test 1234567890", cfg)
    for factor in (0.999, 1.001):
        new_len = int(round(encoded.samples.size * factor))
        x_old = np.arange(encoded.samples.size, dtype=np.float64)
        x_new = np.linspace(0, encoded.samples.size - 1, new_len)
        warped = np.interp(x_new, x_old, encoded.samples).astype(np.float32)
        result = decode_audio(warped, cfg)
        assert result.ok, f"drift factor {factor}: {result.error_message}"
        assert result.text == "Clock drift test 1234567890"


def test_fallback_to_other_bit_rates():
    cfg_sender = AudioConfig(bit_rate=600)
    encoded = encode_message("Different speed setting", cfg_sender)
    cfg_receiver = AudioConfig(bit_rate=300)
    strict = decode_audio(encoded.samples, cfg_receiver, try_other_rates=False)
    assert not strict.ok
    flexible = decode_audio(encoded.samples, cfg_receiver, try_other_rates=True)
    assert flexible.ok and flexible.text == "Different speed setting"
    assert flexible.bit_rate == 600
    assert flexible.matched_rate_index > 0


def test_maximum_payload_at_default_rate():
    text = "A" * 512
    cfg = AudioConfig()
    encoded = encode_message(text, cfg)
    assert encoded.duration_s > 13.0
    result = decode_audio(encoded.samples, cfg)
    assert result.ok and result.text == text


def test_payload_validation():
    with pytest.raises(ValueError):
        encode_message("")
    with pytest.raises(ValueError):
        encode_message("x" * 513)


def test_invalid_configuration():
    with pytest.raises(ValueError):
        AudioConfig(bit_rate=130)  # 48000 % 130 != 0
    with pytest.raises(ValueError):
        AudioConfig(bit_rate=0)
    with pytest.raises(ValueError):
        AudioConfig(f_space=2500, f_mark=2000)
    with pytest.raises(ValueError):
        AudioConfig(preamble_bits=7)


def test_pure_numpy_fallback_without_scipy(monkeypatch):
    """The decoder must produce identical results when SciPy is unavailable."""
    cfg = AudioConfig()
    encoded = encode_message("No SciPy needed ✓ 123", cfg)
    noisy = _add_noise(encoded.samples, 20, seed=3)
    monkeypatch.setattr(audio_decoder, "HAVE_SCIPY", False)
    monkeypatch.setattr(audio_decoder, "_scipy_signal", None)
    result = decode_audio(noisy, cfg)
    assert result.ok and result.text == "No SciPy needed ✓ 123"


def test_decoder_instance_is_reusable():
    cfg = AudioConfig()
    decoder = AudioDecoder(cfg)
    a = decode_audio(encode_message("First", cfg).samples, cfg)
    b = decoder.decode(encode_message("Second", cfg).samples)
    c = decoder.decode(np.zeros(48000, dtype=np.float32))
    assert a.ok and b.ok and b.text == "Second" and not c.ok


def test_downsample_for_display():
    points = downsample_for_display(np.linspace(-1, 1, 1000), 50)
    assert len(points) == 50
    assert max(abs(p) for p in points) <= 1.0
    assert len(downsample_for_display(np.zeros(0), 10)) == 10
