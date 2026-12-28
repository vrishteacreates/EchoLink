"""Audio FSK encoder: text -> binary frame -> continuous-phase FSK waveform.

Physical layer
--------------
* Sample rate: 48 000 Hz (mono, 32-bit float samples in the range -1..1).
* Modulation: binary Frequency Shift Keying (2-FSK, continuous phase).
      bit 1 (mark)  -> 2200 Hz
      bit 0 (space) -> 1200 Hz
* Symbol rate: 150, 300 (default) or 600 bits per second.  At 48 kHz every
  symbol is an integer number of samples (320 / 160 / 80), which keeps the
  transmitter simple and sample-exact.
* Bit order: least-significant bit first inside every byte.
* On-air order: 32 preamble bits ("10" x 16) + SYNC + LENGTH + PAYLOAD + CRC.

The 1200/2200 Hz pair is the classic Bell-202 pair: both tones sit in the
pass-band of phone and laptop speakers/microphones and are far away from
50/60 Hz mains hum.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

import numpy as np

from . import protocol

SAMPLE_RATE = 48000
DEFAULT_BIT_RATE = 300
SUPPORTED_BIT_RATES = (150, 300, 600)
F_SPACE = 1200.0   # bit 0
F_MARK = 2200.0    # bit 1


@dataclass(frozen=True)
class AudioConfig:
    """All adjustable parameters of the audio physical layer."""

    sample_rate: int = SAMPLE_RATE
    bit_rate: int = DEFAULT_BIT_RATE
    f_space: float = F_SPACE
    f_mark: float = F_MARK
    preamble_bits: int = 32
    lead_silence_s: float = 0.15
    trail_silence_s: float = 0.12
    fade_s: float = 0.006

    def __post_init__(self) -> None:
        if self.sample_rate <= 0 or self.bit_rate <= 0:
            raise ValueError("sample_rate and bit_rate must be positive")
        if self.sample_rate % self.bit_rate != 0:
            raise ValueError("sample_rate must be an exact multiple of bit_rate")
        if not (0 < self.f_space < self.f_mark < self.sample_rate / 2):
            raise ValueError("tone frequencies must satisfy 0 < f_space < f_mark < sample_rate/2")
        if self.preamble_bits < 8 or self.preamble_bits % 2 != 0:
            raise ValueError("preamble_bits must be an even number >= 8")

    @property
    def samples_per_bit(self) -> int:
        return self.sample_rate // self.bit_rate

    @property
    def bit_period_s(self) -> float:
        return 1.0 / self.bit_rate

    def to_dict(self) -> dict:
        return {
            "sample_rate": self.sample_rate,
            "bit_rate": self.bit_rate,
            "f_space": self.f_space,
            "f_mark": self.f_mark,
            "preamble_bits": self.preamble_bits,
            "lead_silence_s": self.lead_silence_s,
            "trail_silence_s": self.trail_silence_s,
        }


@dataclass
class EncodedAudio:
    """Result of encoding one message."""

    text: str
    payload: bytes
    bits: np.ndarray                 # full bit stream (preamble + sync + frame)
    samples: np.ndarray              # float32 mono waveform, peak ~= 1.0
    config: AudioConfig
    preamble_bits: int
    data_bits: int                   # bits after the preamble (sync + frame)
    duration_s: float
    frame_bytes: bytes = field(repr=False, default=b"")

    @property
    def bit_rate(self) -> int:
        return self.config.bit_rate


def message_bits(text: str, config: AudioConfig | None = None) -> np.ndarray:
    """Convert ``text`` into the complete on-air bit sequence."""
    config = config or AudioConfig()
    payload = protocol.text_to_payload(text)
    preamble = protocol.alternating_preamble(config.preamble_bits)
    frame_bits = protocol.bytes_to_bits(protocol.SYNC_BYTES + protocol.build_frame(payload))
    return np.concatenate([preamble, frame_bits])


def bits_to_samples(bits: np.ndarray, config: AudioConfig) -> np.ndarray:
    """Render a bit sequence as continuous-phase FSK samples (no silence)."""
    bits = np.asarray(bits, dtype=bool)
    spb = config.samples_per_bit
    n = len(bits) * spb
    out = np.empty(n, dtype=np.float64)
    if n == 0:
        return out.astype(np.float32)

    # Phase accumulator in radians, advanced by 2*pi*f*T for every symbol.
    phase = 0.0
    step_scale = 2.0 * np.pi / config.sample_rate
    idx = np.arange(spb, dtype=np.float64)
    for i, bit in enumerate(bits):
        freq = config.f_mark if bit else config.f_space
        out[i * spb:(i + 1) * spb] = np.sin(phase + step_scale * freq * idx)
        phase = (phase + step_scale * freq * spb) % (2.0 * np.pi)

    # Short raised-cosine fade-out on the very last samples avoids a click.
    fade_n = min(int(config.fade_s * config.sample_rate), n)
    if fade_n > 1:
        ramp = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fade_n)))
        out[n - fade_n:] *= ramp
    return out.astype(np.float32)


def encode_bits(bits: np.ndarray, config: AudioConfig | None = None) -> np.ndarray:
    """Render bits with leading/trailing silence into a complete waveform."""
    config = config or AudioConfig()
    tone = bits_to_samples(bits, config).astype(np.float64)
    lead = np.zeros(int(round(config.lead_silence_s * config.sample_rate)), dtype=np.float64)
    trail = np.zeros(int(round(config.trail_silence_s * config.sample_rate)), dtype=np.float64)
    result = np.concatenate([lead, tone, trail])
    # Keep headroom and a predictable peak so the transmitter only has to
    # apply the user's volume setting.
    peak = float(np.max(np.abs(result))) if result.size else 0.0
    if peak > 0:
        result = result * (0.95 / peak)
    return result.astype(np.float32)


def encode_message(text: str, config: AudioConfig | None = None) -> EncodedAudio:
    """Encode ``text`` into a complete, ready-to-play FSK waveform."""
    config = config or AudioConfig()
    payload = protocol.text_to_payload(text)
    preamble = protocol.alternating_preamble(config.preamble_bits)
    frame_bits = protocol.bytes_to_bits(protocol.SYNC_BYTES + protocol.build_frame(payload))
    bits = np.concatenate([preamble, frame_bits]).astype(bool)
    samples = encode_bits(bits, config)
    return EncodedAudio(
        text=text,
        payload=payload,
        bits=bits,
        samples=samples,
        config=config,
        preamble_bits=int(len(preamble)),
        data_bits=int(len(frame_bits)),
        duration_s=len(samples) / float(config.sample_rate),
        frame_bytes=protocol.build_frame(payload),
    )


def estimate_duration_s(n_payload_bytes: int, config: AudioConfig | None = None) -> float:
    """Estimated on-air duration of a message of ``n_payload_bytes`` bytes."""
    config = config or AudioConfig()
    total_bits = config.preamble_bits + len(protocol.SYNC_BYTES) * 8 + 8 * (n_payload_bytes + protocol.FRAME_OVERHEAD)
    return (total_bits / config.bit_rate) + config.lead_silence_s + config.trail_silence_s


def samples_to_pcm16(samples: np.ndarray) -> bytes:
    """Convert float samples (-1..1) to little-endian signed 16-bit PCM bytes."""
    clipped = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def write_wav(path: str, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
    """Write float mono samples to a 16-bit PCM WAV file (stdlib only)."""
    import wave

    with wave.open(path, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(int(sample_rate))
        wav.writeframes(samples_to_pcm16(samples))


def downsample_for_display(samples: np.ndarray, points: int = 160) -> List[float]:
    """Return a small peak-preserving preview of a waveform for the GUI."""
    samples = np.asarray(samples, dtype=np.float32)
    if samples.size == 0:
        return [0.0] * points
    # Pad/split into ``points`` chunks and keep the sample with the largest
    # magnitude in each chunk so the visual character of the signal survives.
    idx = np.linspace(0, samples.size, points + 1).astype(int)
    out: List[float] = []
    for a, b in zip(idx[:-1], idx[1:]):
        if b <= a:
            out.append(0.0)
            continue
        chunk = samples[a:b]
        j = int(np.argmax(np.abs(chunk)))
        out.append(float(chunk[j]))
    return out


def rms(samples: np.ndarray) -> float:
    """Root-mean-square amplitude of a sample block."""
    arr = np.asarray(samples, dtype=np.float64)
    if arr.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(arr * arr)))
