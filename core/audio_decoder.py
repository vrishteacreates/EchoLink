"""Audio FSK decoder: captured waveform -> non-coherent detection -> text.

How the receiver works
----------------------
1.  Captured audio (48 kHz) is low-pass filtered and reduced to an internal
    rate of 12 kHz.  Both tones (1200 Hz and 2200 Hz) fit comfortably below
    the 6 kHz Nyquist limit and the fourth-order reduction makes decoding
    roughly four times faster in pure NumPy.
2.  The signal is band-pass filtered (about 800-2800 Hz) to reject rumble,
    mains hum and high-frequency hiss.  SciPy is used when installed,
    otherwise a pure NumPy FFT filter does the same job.
3.  For each tone a *sliding one-symbol correlator* measures how much energy
    the last symbol-length window contains at that exact frequency.  The
    window is tapered with a Hann shape (strong in the middle, weak at the
    edges) so energy from the neighbouring symbols - caused by room echo and
    the loudspeaker's slow decay - has much less effect on the decision.
    Comparing the two energies gives a signed confidence score, in [-1, +1],
    for every possible bit ending position.
4.  The receiver does not know where the frame starts inside the captured
    audio, so it tries eight symbol alignments.  For every alignment it looks
    for the 32-bit alternating preamble followed by the 16-bit SYNC marker.
5.  Once SYNC is found, LENGTH, PAYLOAD and CRC are extracted and verified.
    A frame is only accepted if the CRC matches, the payload is valid UTF-8
    and the average tone-separation confidence is reasonably high.  This
    makes false positives from random noise practically impossible.
6.  When the CRC fails, the decoder tries a small *repair*: the flightiest
    bits (those with the smallest tone separation, where room echo or noise
    can flip the decision) are flipped back, one or two at a time.  A repair
    is only accepted when the frame then passes the same length, CRC and
    UTF-8 checks, so a repaired message is still protected by the checksum.
    Heavily damaged frames stay rejected.

The detector is *non-coherent* (it uses tone energy, not carrier phase), which
makes it tolerant of the phase shifts caused by room reverberation,
speaker/microphone frequency response and automatic gain control.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import List, Optional, Sequence, Tuple

import numpy as np

from . import protocol
from .audio_encoder import AudioConfig, DEFAULT_BIT_RATE, SUPPORTED_BIT_RATES, SAMPLE_RATE

try:  # SciPy is optional - the decoder works without it.
    from scipy import signal as _scipy_signal

    HAVE_SCIPY = True
except Exception:  # pragma: no cover - exercised only on systems without SciPy
    _scipy_signal = None
    HAVE_SCIPY = False

# Error codes (kept as constants so the GUI can map them to helpful text)
ERR_NO_SIGNAL = "no_signal"
ERR_WEAK_SIGNAL = "weak"
ERR_CRC = "crc"
ERR_FRAMING = "framing"
ERR_ENCODING = "encoding"
ERR_TOO_SHORT = "too_short"

ERROR_MESSAGES = {
    ERR_NO_SIGNAL: "No EchoLink sound signal was found in the captured audio.",
    ERR_WEAK_SIGNAL: "A signal was detected but it was too weak or noisy to decode. Move closer and try again.",
    ERR_CRC: "A message was detected but its CRC checksum failed - the data was corrupted by noise or interference.",
    ERR_FRAMING: "A signal was detected but the frame was invalid. The transmission may have been cut off, interrupted, or used different settings.",
    ERR_ENCODING: "A frame passed the checksum but did not contain valid UTF-8 text.",
    ERR_TOO_SHORT: "The captured audio is too short to contain a complete message.",
}

# Band-pass limits used before demodulation (Hz).
BANDPASS_LOW_HZ = 800.0
BANDPASS_HIGH_HZ = 2800.0

# Internal processing rate (Hz).  Decimation factor = sample_rate / 12000.
INTERNAL_RATE = 12000
_MIN_CONFIDENCE = 0.30
_FAILURE_PRIORITY = {ERR_ENCODING: 5, ERR_CRC: 4, ERR_FRAMING: 3, ERR_WEAK_SIGNAL: 2, ERR_TOO_SHORT: 1, ERR_NO_SIGNAL: 0}

# CRC repair limits: only the N least reliable frame bits are tried, singly
# and in pairs.  A repair must pass the full frame check to be accepted.
MAX_REPAIR_CANDIDATES = 12
MAX_REPAIR_FLIPS = 2


@dataclass
class AudioDecodeResult:
    """Outcome of decoding one captured audio buffer."""

    ok: bool
    text: Optional[str] = None
    payload: bytes = b""
    error_code: str = ""
    error_message: str = ""
    bit_rate: int = DEFAULT_BIT_RATE
    confidence: float = 0.0
    start_s: float = 0.0          # approximate start of the frame in the buffer
    frame_bits: int = 0           # number of bits from preamble start to CRC end
    matched_rate_index: int = 0   # 0 = configured bit rate, >0 = fallback rate
    repaired_bits: int = 0        # >0 when the CRC repair flipped bits

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "text": self.text,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "bit_rate": self.bit_rate,
            "confidence": round(self.confidence, 3),
            "start_s": round(self.start_s, 4),
            "frame_bits": self.frame_bits,
            "matched_rate_index": self.matched_rate_index,
            "repaired_bits": self.repaired_bits,
        }


def _failure(code: str, bit_rate: int, confidence: float = 0.0) -> AudioDecodeResult:
    return AudioDecodeResult(
        ok=False,
        error_code=code,
        error_message=ERROR_MESSAGES.get(code, "Could not decode the audio."),
        bit_rate=bit_rate,
        confidence=confidence,
    )


# ---------------------------------------------------------------------------
# Signal-processing helpers
# ---------------------------------------------------------------------------
def _lowpass_decimate(x: np.ndarray, factor: int) -> np.ndarray:
    """Reduce the sample rate by an integer ``factor`` with anti-alias filtering."""
    if factor <= 1:
        return np.asarray(x, dtype=np.float64).copy()
    if HAVE_SCIPY and _scipy_signal is not None:
        return _scipy_signal.resample_poly(x, 1, factor).astype(np.float64)
    # NumPy fallback: windowed-sinc FIR low-pass, then take every factor-th sample.
    cutoff = 0.42 / factor                      # cycles per input sample
    taps = 8 * factor + 1
    n = np.arange(taps, dtype=np.float64) - (taps - 1) / 2.0
    kernel = 2.0 * cutoff * np.sinc(2.0 * cutoff * n) * np.hamming(taps)
    kernel /= np.sum(kernel)
    filtered = np.convolve(x, kernel, mode="same")
    return filtered[::factor].astype(np.float64)


def _bandpass(x: np.ndarray, sample_rate: int) -> np.ndarray:
    """Zero-phase band-pass filter around the two FSK tones."""
    if x.size < 32:
        return x - np.mean(x)
    if HAVE_SCIPY and _scipy_signal is not None:
        nyquist = sample_rate / 2.0
        low = min(BANDPASS_LOW_HZ, nyquist * 0.80)
        high = min(BANDPASS_HIGH_HZ, nyquist * 0.97)
        sos = _scipy_signal.butter(4, [low, high], btype="bandpass", fs=sample_rate, output="sos")
        padlen = 3 * (2 * len(sos) + 1)
        if x.size > padlen:
            return _scipy_signal.sosfiltfilt(sos, x)
        return _scipy_signal.sosfilt(sos, x)
    # NumPy fallback: FFT brick-wall band-pass with softly tapered edges.
    n = x.size
    spectrum = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1.0 / sample_rate)
    mask = np.zeros_like(freqs)
    mask[(freqs >= BANDPASS_LOW_HZ) & (freqs <= BANDPASS_HIGH_HZ)] = 1.0
    edge = (freqs >= BANDPASS_LOW_HZ - 50.0) & (freqs < BANDPASS_LOW_HZ)
    mask[edge] = 0.5 * (1 - np.cos(np.pi * (freqs[edge] - (BANDPASS_LOW_HZ - 50.0)) / 50.0))
    edge = (freqs > BANDPASS_HIGH_HZ) & (freqs <= BANDPASS_HIGH_HZ + 50.0)
    mask[edge] = 0.5 * (1 + np.cos(np.pi * (freqs[edge] - BANDPASS_HIGH_HZ) / 50.0))
    return np.fft.irfft(spectrum * mask, n)


@lru_cache(maxsize=32)
def _periodic_reference(freq_int: int, sample_rate: int) -> np.ndarray:
    """Complex exponential e^(-j 2*pi*f*n/fs) tiled over its exact period."""
    period = sample_rate // math.gcd(freq_int, sample_rate)
    k = np.arange(period, dtype=np.float64)
    return np.exp(-2j * np.pi * freq_int * k / sample_rate)


def _mix_down(x: np.ndarray, freq: float, sample_rate: int) -> np.ndarray:
    """Multiply ``x`` by e^(-j 2*pi*f*t) to shift the tone at ``f`` to DC."""
    if abs(freq - round(freq)) < 1e-9:
        ref = _periodic_reference(int(round(freq)), sample_rate)
        reps = (x.size + ref.size - 1) // ref.size
        return x * np.tile(ref, reps)[: x.size]
    n = np.arange(x.size, dtype=np.float64)
    return x * np.exp(-2j * np.pi * freq * n / sample_rate)


def _sliding_tone_sum(x: np.ndarray, freq: float, window: int, sample_rate: int) -> np.ndarray:
    """Complex sliding sum of ``freq`` in every window of ``window`` samples.

    ``result[s]`` is ``sum(x[s+j] * e^(-j*2*pi*freq*j/fs), j=0..window-1)`` - the
    sum is referenced to the window start, so sums of different frequencies
    can be added together.  Runs in O(N) using prefix sums.
    """
    mixed = _mix_down(x, freq, sample_rate)
    prefix = np.empty(x.size + 1, dtype=np.complex128)
    prefix[0] = 0.0
    np.cumsum(mixed, out=prefix[1:])
    window_sums = prefix[window:] - prefix[:-window]      # windows starting at s
    # _mix_down multiplies sample s by e^(-j*2*pi*freq*s/fs); undo that phase
    # so the result only depends on the position inside the window.
    if abs(freq - round(freq)) < 1e-9:
        f = int(round(freq))
        period = sample_rate // math.gcd(f, sample_rate)
        k = np.arange(period, dtype=np.float64)
        ref = np.exp(2j * np.pi * f * k / sample_rate)
        reps = (window_sums.size + period - 1) // period
        return window_sums * np.tile(ref, reps)[: window_sums.size]
    s = np.arange(window_sums.size, dtype=np.float64)
    return window_sums * np.exp(2j * np.pi * freq * s / sample_rate)


def sliding_tone_energy(
    x: np.ndarray, freq: float, window: int, sample_rate: int, tapered: bool = False
) -> np.ndarray:
    """Energy of ``freq`` in every trailing window of ``window`` samples.

    ``result[n]`` is ``|sum(x[n-window+1 : n+1] * w * e^(-j*2*pi*f*k/fs))|``,
    where ``w`` is a plain rectangle by default, or a Hann taper (``tapered``)
    that gives the middle of the window more weight and its edges less.
    Entries before ``window-1`` are zero.  Runs in O(N) using prefix sums.
    """
    n = x.size
    energy = np.zeros(n, dtype=np.float64)
    if n < window:
        return energy
    if tapered and window >= 3:
        # Hann window w[j] = 0.5 - 0.25*e^(+j*h*j) - 0.25*e^(-j*h*j) with
        # h = 2*pi/(window-1).  Multiplying by e^(-j*omega*j) turns each part
        # into a plain sliding sum at frequency omega, omega - h', omega + h',
        # so the tapered sum costs three prefix-sum passes and stays O(N).
        offset_hz = sample_rate / float(window - 1)
        centre = _sliding_tone_sum(x, freq, window, sample_rate)
        lower = _sliding_tone_sum(x, freq - offset_hz, window, sample_rate)
        upper = _sliding_tone_sum(x, freq + offset_hz, window, sample_rate)
        energy[window - 1:] = np.abs(0.5 * centre - 0.25 * lower - 0.25 * upper)
        return energy
    mixed = _mix_down(x, freq, sample_rate)
    prefix = np.empty(n + 1, dtype=np.complex128)
    prefix[0] = 0.0
    np.cumsum(mixed, out=prefix[1:])
    window_sums = prefix[window:] - prefix[:-window]      # starts 0 .. n-window
    energy[window - 1:] = np.abs(window_sums)
    return energy


def discriminator_at_rate(x: np.ndarray, f_space: float, f_mark: float, window: int, sample_rate: int) -> np.ndarray:
    """Score every symbol window: >0 means bit 1 (mark), <0 means bit 0."""
    x = np.asarray(x, dtype=np.float64)
    if x.size < window:
        return np.zeros(x.size, dtype=np.float64)
    e_mark = sliding_tone_energy(x, f_mark, window, sample_rate, tapered=True)
    e_space = sliding_tone_energy(x, f_space, window, sample_rate, tapered=True)
    return (e_mark - e_space) / (e_mark + e_space + 1e-12)


def fsk_discriminator(samples: np.ndarray, config: AudioConfig, bandwidth_limit: bool = True) -> np.ndarray:
    """Convenience wrapper: per-sample FSK score at ``config.sample_rate``."""
    x = np.asarray(samples, dtype=np.float64)
    if x.size == 0:
        return np.zeros(0, dtype=np.float64)
    x = x - np.mean(x)
    if bandwidth_limit:
        x = _bandpass(x, config.sample_rate)
    return discriminator_at_rate(x, config.f_space, config.f_mark, config.samples_per_bit, config.sample_rate)


# ---------------------------------------------------------------------------
# Decoder
# ---------------------------------------------------------------------------
class AudioDecoder:
    """Decode EchoLink FSK audio back into text."""

    def __init__(self, config: Optional[AudioConfig] = None, min_confidence: float = _MIN_CONFIDENCE):
        self.config = config or AudioConfig()
        self.min_confidence = float(min_confidence)
        self._sync_bits = protocol.bytes_to_bits(protocol.SYNC_BYTES)
        self._preamble_pattern = protocol.alternating_preamble(self.config.preamble_bits)

    # ------------------------------------------------------------------ API
    def decode(
        self,
        samples: Sequence[float] | np.ndarray,
        *,
        try_other_rates: bool = False,
        rate_order: Optional[Sequence[int]] = None,
    ) -> AudioDecodeResult:
        """Decode ``samples`` captured at ``config.sample_rate`` (mono, -1..1).

        The configured bit rate is always tried first.  If it fails and
        ``try_other_rates`` is True, the other supported rates are tried too,
        which lets a receiver understand a sender that used different speed
        settings.
        """
        x = np.asarray(samples, dtype=np.float32).ravel().astype(np.float64)
        if x.size == 0:
            return _failure(ERR_NO_SIGNAL, self.config.bit_rate)

        if rate_order is not None:
            rates = [int(r) for r in rate_order]
        else:
            rates = [self.config.bit_rate]
            if try_other_rates:
                rates += [r for r in SUPPORTED_BIT_RATES if r != self.config.bit_rate]

        factor = int(round(self.config.sample_rate / INTERNAL_RATE))
        if factor < 1 or abs(factor * INTERNAL_RATE - self.config.sample_rate) > 0.5:
            # Unusual sample rate: keep full rate instead of decimating.
            internal_rate = self.config.sample_rate
            factor = 1
        else:
            internal_rate = INTERNAL_RATE
        x = x - np.mean(x)
        if factor > 1:
            x = _lowpass_decimate(x, factor)
        x = _bandpass(x, internal_rate)

        best: Optional[AudioDecodeResult] = None
        for index, rate in enumerate(rates):
            result = self._decode_at_rate(x, internal_rate, rate)
            result.matched_rate_index = index
            if result.ok:
                return result
            if best is None or _FAILURE_PRIORITY[result.error_code] > _FAILURE_PRIORITY[best.error_code]:
                best = result
        return best if best is not None else _failure(ERR_NO_SIGNAL, self.config.bit_rate)

    # -------------------------------------------------------------- internals
    def _decode_at_rate(self, x: np.ndarray, fs: int, bit_rate: int) -> AudioDecodeResult:
        """Scan one pre-filtered signal (at internal rate ``fs``) at ``bit_rate``."""
        cfg = self.config
        if fs % bit_rate != 0:
            return _failure(ERR_FRAMING, bit_rate)
        window = fs // bit_rate
        preamble_len = len(self._preamble_pattern)
        sync_len = len(self._sync_bits)
        # Smallest possible frame: preamble + sync + length(2) + 1 byte + crc(2)
        min_bits = preamble_len + sync_len + 32 + 8 + 16
        if x.size < window * min_bits:
            return _failure(ERR_NO_SIGNAL, bit_rate)

        score = discriminator_at_rate(x, cfg.f_space, cfg.f_mark, window, fs)
        step = max(1, window // 8)
        best_failure: Optional[AudioDecodeResult] = None
        best_ok: Optional[AudioDecodeResult] = None

        def remember(code: str, confidence: float) -> None:
            nonlocal best_failure
            if best_failure is None or _FAILURE_PRIORITY[code] > _FAILURE_PRIORITY[best_failure.error_code]:
                best_failure = _failure(code, bit_rate, confidence)

        # Every offset is a different guess of where symbol boundaries fall.
        # At 300 bps (window = 40 samples at 12 kHz) we try offsets 0,5,10,
        # ..., 35 - eight alignments per symbol, so an arbitrary start
        # position is always within 1/16 symbol of the true alignment.
        for offset in range(0, window, step):
            sym_scores = score[offset + window - 1:: window]
            n_bits = sym_scores.size
            if n_bits < min_bits:
                continue
            bits = sym_scores > 0.0

            # Locate the 16-bit SYNC word, only at positions preceded by the
            # alternating preamble (tolerant to 25% preamble errors).
            for idx in self._find_sync_positions(bits, preamble_len, sync_len):
                pre = bits[idx - preamble_len: idx]
                if np.count_nonzero(pre == self._preamble_pattern) < int(0.75 * preamble_len):
                    continue
                data_start = idx + sync_len
                if data_start + 32 > n_bits:
                    remember(ERR_FRAMING, 0.0)
                    continue
                length = int.from_bytes(protocol.bits_to_bytes(bits[data_start: data_start + 16]), "big")
                if not (protocol.MIN_PAYLOAD <= length <= protocol.MAX_PAYLOAD):
                    remember(ERR_FRAMING, 0.0)
                    continue
                needed = 16 + 8 * length + 16
                if data_start + needed > n_bits:
                    remember(ERR_FRAMING, 0.0)
                    continue
                end = data_start + needed
                frame_slice = bits[data_start:end]
                frame_bytes = protocol.bits_to_bytes(frame_slice)
                confidence = float(np.mean(np.abs(sym_scores[idx:end])))
                parsed = protocol.parse_frame(frame_bytes)
                repaired = 0
                if not parsed.ok and parsed.error_code == protocol.ERR_CRC:
                    fix = self._repair_crc(frame_slice, sym_scores[data_start:end])
                    if fix is not None:
                        parsed, repaired = fix
                if not parsed.ok:
                    if parsed.error_code == protocol.ERR_ENCODING:
                        code = ERR_ENCODING
                    elif parsed.error_code == protocol.ERR_CRC:
                        code = ERR_CRC
                    else:
                        code = ERR_FRAMING
                    remember(code, confidence)
                    continue
                if confidence < self.min_confidence:
                    remember(ERR_WEAK_SIGNAL, confidence)
                    continue
                candidate = AudioDecodeResult(
                    ok=True,
                    text=parsed.payload.decode("utf-8"),
                    payload=parsed.payload,
                    bit_rate=bit_rate,
                    confidence=confidence,
                    start_s=(offset + (idx - preamble_len) * window) / float(fs),
                    frame_bits=end - (idx - preamble_len),
                    repaired_bits=repaired,
                )
                # Keep scanning: an alignment slightly off the true symbol
                # boundaries still decodes, but with lower confidence.  We
                # want the alignment with the strongest tone separation.
                if best_ok is None or candidate.confidence > best_ok.confidence:
                    best_ok = candidate

        if best_ok is not None:
            return best_ok
        if best_failure is not None:
            return best_failure
        return _failure(ERR_NO_SIGNAL, bit_rate)

    def _repair_crc(self, frame_bits: np.ndarray, sym_scores: np.ndarray):
        """Try to repair a frame that failed its CRC with 1 or 2 bit flips.

        Only the ``MAX_REPAIR_CANDIDATES`` symbols with the smallest tone
        separation (the bits most likely to be wrong) are flipped.  Returns
        ``(ParseResult, number_of_flips)`` or ``None`` when no repair passes
        the full frame check (length, CRC, UTF-8).
        """
        margins = np.abs(np.asarray(sym_scores, dtype=np.float64))
        if margins.size == 0 or margins.size != frame_bits.size:
            return None
        order = np.argsort(margins, kind="stable")[:MAX_REPAIR_CANDIDATES]
        for n_flips in range(1, MAX_REPAIR_FLIPS + 1):
            for combo in itertools.combinations(order.tolist(), n_flips):
                trial = np.array(frame_bits, dtype=bool, copy=True)
                trial[list(combo)] = ~trial[list(combo)]
                parsed = protocol.parse_frame(protocol.bits_to_bytes(trial))
                if parsed.ok:
                    return parsed, n_flips
        return None

    def _find_sync_positions(self, bits: np.ndarray, preamble_len: int, sync_len: int) -> List[int]:
        """Indices where the SYNC pattern starts in ``bits`` (after a preamble)."""
        n = bits.size
        if n < preamble_len + sync_len:
            return []
        view = np.lib.stride_tricks.sliding_window_view(bits[preamble_len:], sync_len)
        matches = np.all(view == self._sync_bits, axis=1)
        return [int(p) + preamble_len for p in np.flatnonzero(matches)]


def decode_audio(
    samples: Sequence[float] | np.ndarray,
    config: Optional[AudioConfig] = None,
    *,
    try_other_rates: bool = False,
) -> AudioDecodeResult:
    """Convenience wrapper: decode a whole buffer with fresh decoder state."""
    return AudioDecoder(config).decode(samples, try_other_rates=try_other_rates)


def is_audio_signal_present(samples: np.ndarray, config: Optional[AudioConfig] = None) -> bool:
    """Quick diagnostic: does the buffer contain FSK-like alternating tone energy?"""
    config = config or AudioConfig()
    score = fsk_discriminator(np.asarray(samples, dtype=np.float64), config)
    if score.size < config.samples_per_bit * 4:
        return False
    sym = np.abs(score[config.samples_per_bit - 1:: config.samples_per_bit])
    return bool(np.mean(sym > 0.5) > 0.6)
