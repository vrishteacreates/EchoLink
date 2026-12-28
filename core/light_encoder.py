"""Light (optical) encoder: text -> binary frame -> timed bright/dark cells.

Physical layer
--------------
* On-Off Keying (OOK): a bright cell is a ``1`` bit, a dark cell is ``0``.
* One bit occupies one *cell* of ``cell_ms`` milliseconds (default 80 ms,
  i.e. 12.5 bits per second).  A longer cell is easier for a camera to see;
  a shorter cell is faster but needs a bright, glare-free setup.
* On-air cell order: 16 alternating preamble cells ``1,0,1,0,...`` followed
  by SYNC + LENGTH + PAYLOAD + CRC, converted to bits LSB-first.
* The data part is *bit-stuffed*: after four equal bits the encoder inserts
  the opposite bit.  This guarantees that at least one bright and one dark
  cell occur in every short window, which lets the receiver remove ambient
  light and camera auto-exposure drift reliably.  Stuff bits are removed by
  the decoder before parsing the frame.

The encoder only produces the cell sequence; timing, screen flashing and
torch control live in ``core/light_transmitter.py`` and the UI.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

import numpy as np

from . import protocol

DEFAULT_CELL_MS = 80
MIN_CELL_MS = 60
MAX_CELL_MS = 150
# Light is ~10x slower than sound, so light messages are capped at 160 bytes
# of UTF-8 (about 2 minutes at the default 80 ms cell).  Sound carries up to
# 512 bytes.
MAX_LIGHT_PAYLOAD = 160
LIGHT_PREAMBLE_CELLS = 16
STUFF_AFTER = 4
DEFAULT_LEAD_S = 0.8     # dark "get ready" time before the first cell
DEFAULT_TAIL_S = 0.6     # dark time after the last cell


@dataclass(frozen=True)
class LightConfig:
    """Adjustable parameters of the light physical layer."""

    cell_ms: int = DEFAULT_CELL_MS
    preamble_cells: int = LIGHT_PREAMBLE_CELLS
    lead_s: float = DEFAULT_LEAD_S
    tail_s: float = DEFAULT_TAIL_S
    stuff_after: int = STUFF_AFTER

    def __post_init__(self) -> None:
        if not (MIN_CELL_MS <= self.cell_ms <= MAX_CELL_MS):
            raise ValueError(f"cell_ms must be between {MIN_CELL_MS} and {MAX_CELL_MS}")
        if self.preamble_cells < 8 or self.preamble_cells % 2 != 0:
            raise ValueError("preamble_cells must be an even number >= 8")
        if self.stuff_after < 3:
            raise ValueError("stuff_after must be at least 3")

    @property
    def cell_s(self) -> float:
        return self.cell_ms / 1000.0

    @property
    def bit_rate(self) -> float:
        return 1000.0 / self.cell_ms

    def to_dict(self) -> dict:
        return {
            "cell_ms": self.cell_ms,
            "cell_s": self.cell_s,
            "preamble_cells": self.preamble_cells,
            "lead_s": self.lead_s,
            "tail_s": self.tail_s,
            "stuff_after": self.stuff_after,
        }


@dataclass
class EncodedLight:
    """A complete light transmission, ready to be flashed cell by cell."""

    text: str
    payload: bytes
    cells: np.ndarray            # bool array: True = bright, False = dark
    config: LightConfig
    preamble_cells: int
    data_bits: int               # bits before bit-stuffing (sync + frame)
    stuffed_bits: int            # bits after bit-stuffing
    frame_bytes: bytes

    @property
    def total_cells(self) -> int:
        return int(self.cells.size)

    @property
    def cell_s(self) -> float:
        return self.config.cell_s

    @property
    def duration_s(self) -> float:
        """Total time including the dark lead-in and tail."""
        return self.config.lead_s + self.total_cells * self.config.cell_s + self.config.tail_s

    def cell_start_time(self, index: int) -> float:
        """Start time of cell ``index`` relative to the start of the lead-in."""
        return self.config.lead_s + index * self.config.cell_s


# ---------------------------------------------------------------------------
# Bit stuffing (guarantees runs of at most ``after`` equal bits)
# ---------------------------------------------------------------------------
def stuff_bits(data_bits: np.ndarray, after: int = STUFF_AFTER) -> np.ndarray:
    """Insert a complement bit after every ``after`` consecutive equal bits."""
    bits = np.asarray(data_bits, dtype=bool)
    out = np.empty(bits.size + bits.size // after + 2, dtype=bool)
    n = 0
    run_value = False
    run_len = 0
    for bit in bits.tolist():
        out[n] = bit
        n += 1
        if bit == run_value:
            run_len += 1
        else:
            run_value = bit
            run_len = 1
        if run_len == after:
            out[n] = not bit
            n += 1
            run_value = not bit
            run_len = 1
    return out[:n].copy()


def unstuff_bits(bits: np.ndarray, after: int = STUFF_AFTER, max_data_bits: int | None = None) -> Tuple[np.ndarray, bool, int]:
    """Remove bit-stuffing and return ``(data_bits, ok, consumed)``.

    ``consumed`` is the number of input bits that were read (including removed
    stuff bits).  ``ok`` is False when a stuff bit is missing where the rule
    requires one.  ``max_data_bits`` stops the process as soon as that many
    data bits have been recovered; this is required because the dark tail
    *after* a frame does not follow the stuffing rule and must not be treated
    as part of the frame.
    """
    src = np.asarray(bits, dtype=bool)
    out = np.empty(src.size, dtype=bool)
    n = 0
    i = 0
    size = src.size
    run_value = False
    run_len = 0
    while i < size:
        bit = bool(src[i])
        i += 1
        out[n] = bit
        n += 1
        if max_data_bits is not None and n >= max_data_bits:
            break
        if run_len > 0 and bit == run_value:
            run_len += 1
        else:
            run_value = bit
            run_len = 1
        if run_len == after:
            # The next input bit must be the complement (a stuff bit).
            if i >= size:
                break
            if bool(src[i]) == bit:
                return out[:n].copy(), False, i
            i += 1                       # drop the stuff bit
            run_value = not bit
            run_len = 1
    return out[:n].copy(), True, i


# ---------------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------------
def encode_message(text: str, config: LightConfig | None = None) -> EncodedLight:
    """Convert ``text`` into the complete sequence of bright/dark cells."""
    config = config or LightConfig()
    payload = protocol.text_to_payload(text)
    if len(payload) > MAX_LIGHT_PAYLOAD:
        raise ValueError(
            f"Light mode is slow: this message is {len(payload)} bytes but light messages are limited to "
            f"{MAX_LIGHT_PAYLOAD} bytes. Shorten the text or use Sound mode."
        )
    frame_bytes = protocol.SYNC_BYTES + protocol.build_frame(payload)
    data_bits = protocol.bytes_to_bits(frame_bytes)
    stuffed = stuff_bits(data_bits, config.stuff_after)
    preamble = protocol.alternating_preamble(config.preamble_cells)
    cells = np.concatenate([preamble, stuffed]).astype(bool)
    return EncodedLight(
        text=text,
        payload=payload,
        cells=cells,
        config=config,
        preamble_cells=int(preamble.size),
        data_bits=int(data_bits.size),
        stuffed_bits=int(stuffed.size),
        frame_bytes=frame_bytes,
    )


def estimate_duration_s(n_payload_bytes: int, config: LightConfig | None = None) -> float:
    """Estimated duration of a light transmission of ``n_payload_bytes`` bytes."""
    config = config or LightConfig()
    data_bits = len(protocol.SYNC_BYTES) * 8 + (n_payload_bytes + protocol.FRAME_OVERHEAD) * 8
    stuffed = data_bits + data_bits // config.stuff_after
    return config.lead_s + (config.preamble_cells + stuffed) * config.cell_s + config.tail_s
