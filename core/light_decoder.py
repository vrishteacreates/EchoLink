"""Light decoder: camera brightness samples -> cells -> text.

The receiving camera does not deliver neat, equally spaced samples.  Frames
arrive at roughly 30 fps with jitter, auto-exposure changes the overall
brightness and the transmission may start at any moment.  The decoder handles
all of this in four steps:

1.  **Resample** the (timestamp, brightness) series onto a uniform 4 ms grid.
2.  **Normalise** brightness with a sliding mid-range filter (9 cells wide).
    Because the encoder bit-stuffs the data, any 5 consecutive cells contain
    both a bright and a dark cell, so the mid-range always tracks the true
    "middle" brightness even in long runs of equal bits.  Subtracting it and
    dividing by half the range removes ambient light and auto-exposure drift,
    leaving roughly -1 (dark) to +1 (bright).
3.  **Find candidate alignments.**  The start of modulation gives a rough time
    reference.  Around it the decoder tries many candidate start times and
    cell durations (nominal +/- up to 11 %, which covers timer and clock
    differences).  A candidate must show the 16-cell alternating preamble and
    the 16-cell SYNC marker.
4.  **Verify** the frame: remove bit-stuffing, check LENGTH, CRC-16 and UTF-8.
    Only a complete, checksum-valid frame is reported as a message.

A pure function ``decode_light_series`` is exposed for scripts and tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np

from . import protocol
from .light_encoder import (
    DEFAULT_CELL_MS,
    STUFF_AFTER,
    LightConfig,
    unstuff_bits,
)

try:
    from scipy.ndimage import maximum_filter1d as _maximum_filter1d
    from scipy.ndimage import minimum_filter1d as _minimum_filter1d

    HAVE_SCIPY = True
except Exception:  # pragma: no cover - only on systems without SciPy
    _maximum_filter1d = None
    _minimum_filter1d = None
    HAVE_SCIPY = False

ERR_NO_SIGNAL = "no_signal"
ERR_NO_FRAME = "no_frame"
ERR_CRC = "crc"
ERR_FRAMING = "framing"
ERR_ENCODING = "encoding"
ERR_WEAK_SIGNAL = "weak"

ERROR_MESSAGES = {
    ERR_NO_SIGNAL: "No flashing light signal was detected. Start the camera first, then begin the transmission on the other device.",
    ERR_NO_FRAME: "Flashing light was detected but no valid EchoLink frame could be decoded. Hold both devices steady, include the whole bright area in the camera view and avoid glare.",
    ERR_CRC: "A light frame was detected but its CRC checksum failed - some cells were misread. Reduce glare, steady the camera, or raise the screen brightness.",
    ERR_FRAMING: "A light signal was detected but the frame was incomplete or malformed. Keep the camera pointed at the sender until the transmission finishes.",
    ERR_ENCODING: "A light frame passed the checksum but did not contain valid UTF-8 text. Please transmit again.",
    ERR_WEAK_SIGNAL: "A light frame was found but its contrast was too low to trust. Get closer and avoid bright ambient light.",
}

_PRIORITY = {ERR_ENCODING: 5, ERR_CRC: 4, ERR_FRAMING: 3, ERR_WEAK_SIGNAL: 2, ERR_NO_FRAME: 1, ERR_NO_SIGNAL: 0}

# Default set of candidate cell-duration multipliers (ordered by closeness to 1.0).
DEFAULT_CELL_MULTIPLIERS = (1.0, 0.98, 1.02, 0.95, 1.05, 0.92, 1.08, 0.89, 1.11, 0.875, 1.125)

# Fractional positions inside a cell that are sampled and averaged.  The
# central 40 % avoids the transition edges (camera exposure integrates over a
# few milliseconds around each edge).
_CELL_FRACTIONS = np.array([0.30, 0.40, 0.50, 0.60, 0.70], dtype=np.float64)

_MAX_CONTRAST_GRID_SAMPLES = 60000


@dataclass
class LightDecodeResult:
    """Outcome of decoding one brightness series."""

    ok: bool
    text: Optional[str] = None
    payload: bytes = b""
    error_code: str = ""
    error_message: str = ""
    start_s: float = 0.0          # time of the first preamble cell
    cell_s: float = 0.0           # detected cell duration
    confidence: float = 0.0
    modulation_seen: bool = False
    cells_used: int = 0

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "text": self.text,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "start_s": round(self.start_s, 4),
            "cell_s": round(self.cell_s, 5),
            "confidence": round(self.confidence, 3),
            "modulation_seen": self.modulation_seen,
            "cells_used": self.cells_used,
        }


def _failure(code: str, modulation_seen: bool = False, confidence: float = 0.0) -> LightDecodeResult:
    return LightDecodeResult(
        ok=False,
        error_code=code,
        error_message=ERROR_MESSAGES.get(code, "Could not decode the light signal."),
        confidence=confidence,
        modulation_seen=modulation_seen,
    )


# ---------------------------------------------------------------------------
# Sliding-window helpers (SciPy when available, pure NumPy otherwise)
# ---------------------------------------------------------------------------
def _rolling_min(x: np.ndarray, window: int) -> np.ndarray:
    if HAVE_SCIPY and _minimum_filter1d is not None:
        return _minimum_filter1d(x, size=window, mode="nearest")
    half = window // 2
    padded = np.pad(x, (half, half), mode="edge")
    return np.lib.stride_tricks.sliding_window_view(padded, window).min(axis=1)


def _rolling_max(x: np.ndarray, window: int) -> np.ndarray:
    if HAVE_SCIPY and _maximum_filter1d is not None:
        return _maximum_filter1d(x, size=window, mode="nearest")
    half = window // 2
    padded = np.pad(x, (half, half), mode="edge")
    return np.lib.stride_tricks.sliding_window_view(padded, window).max(axis=1)


def normalise_brightness(values: np.ndarray, window: int) -> np.ndarray:
    """Remove ambient light / exposure drift with a sliding mid-range filter.

    Returns values roughly in [-1, +1]: -1 = dark cell, +1 = bright cell.
    """
    lo = _rolling_min(values, window)
    hi = _rolling_max(values, window)
    amplitude = 0.5 * (hi - lo)
    middle = 0.5 * (hi + lo)
    safe = amplitude > 1e-9
    out = np.zeros_like(values, dtype=np.float64)
    out[safe] = (values[safe] - middle[safe]) / amplitude[safe]
    return np.clip(out, -1.0, 1.0)


# ---------------------------------------------------------------------------
# Main decoder
# ---------------------------------------------------------------------------
class LightDecoder:
    """Decode an EchoLink light transmission from recorded brightness samples."""

    def __init__(
        self,
        config: Optional[LightConfig] = None,
        min_contrast: float = 12.0,
        min_confidence: float = 0.40,
    ) -> None:
        self.config = config or LightConfig()
        self.min_contrast = float(min_contrast)
        self.min_confidence = float(min_confidence)
        self._preamble = protocol.alternating_preamble(self.config.preamble_cells)
        self._sync_bits = protocol.bytes_to_bits(protocol.SYNC_BYTES)
        self._stuff_after = int(self.config.stuff_after)
        # Capacity in input bits once every possible payload byte is present.
        data_capacity = len(protocol.SYNC_BYTES) * 8 + 8 * (protocol.MAX_PAYLOAD + protocol.FRAME_OVERHEAD)
        self._stuffed_capacity = data_capacity + data_capacity // self._stuff_after + 4
        self._min_preamble_matches = max(1, self.config.preamble_cells - 2)

    # ------------------------------------------------------------------ API
    def decode(
        self,
        times: Sequence[float],
        values: Sequence[float],
        *,
        min_contrast: Optional[float] = None,
        cell_multipliers: Optional[Sequence[float]] = None,
        max_onsets: int = 4,
    ) -> LightDecodeResult:
        """Decode brightness ``values`` (0-255 or any linear scale) sampled at ``times`` (seconds)."""
        threshold = float(self.min_contrast if min_contrast is None else min_contrast)
        t, v = self._sanitise(times, values)
        if t is None:
            return _failure(ERR_NO_SIGNAL)

        cell = self.config.cell_s
        granularity = cell / 24.0
        # Work on at most ~200 s of history (the longest supported light frame,
        # 160 bytes at 60 ms per cell, lasts a little over 100 s).
        if t[-1] - t[0] > 200.0:
            keep = t >= t[-1] - 200.0
            t, v = t[keep], v[keep]

        grid = np.arange(t[0], t[-1] + granularity * 0.5, granularity)
        if grid.size < 40:
            return _failure(ERR_NO_SIGNAL)
        b = np.interp(grid, t, v)

        # --- 1) normalise brightness -------------------------------------
        # A 5-cell window always contains both a bright and a dark cell (bit
        # stuffing limits runs to 4 cells), yet is short enough to follow
        # camera auto-exposure while a transmission is running.
        w5 = self._odd_window(5.0, cell, granularity)
        hi = _rolling_max(b, w5)
        lo = _rolling_min(b, w5)
        amplitude = 0.5 * (hi - lo)
        middle = 0.5 * (hi + lo)
        y = np.zeros_like(b)
        safe = amplitude > 1e-9
        y[safe] = (b[safe] - middle[safe]) / amplitude[safe]
        np.clip(y, -1.0, 1.0, out=y)

        # --- 2) find onsets of modulation --------------------------------
        local_range = hi - lo
        # Adaptive threshold: half of the strongest contrast in the buffer
        # separates a real transmission from camera noise in a busy scene.
        threshold = max(threshold, 0.5 * float(np.max(local_range)))
        active = local_range >= threshold
        if not np.any(active):
            return _failure(ERR_NO_SIGNAL)
        rising = np.flatnonzero(active[1:] & ~active[:-1]) + 1
        if active[0]:
            rising = np.concatenate(([0], rising))
        if rising.size == 0:
            return _failure(ERR_NO_SIGNAL)

        # Consider the most recent onsets first: scene movement earlier in the
        # buffer should not hide the actual start of the transmission.
        onset_indices = rising[::-1][: max(1, int(max_onsets))]

        multipliers = tuple(cell_multipliers) if cell_multipliers is not None else DEFAULT_CELL_MULTIPLIERS
        grid_index = np.arange(grid.size, dtype=np.float64)
        best_failure: Optional[LightDecodeResult] = None

        def remember(code: str, confidence: float = 0.0) -> None:
            nonlocal best_failure
            if best_failure is None or _PRIORITY[code] > _PRIORITY[best_failure.error_code]:
                best_failure = _failure(code, modulation_seen=True, confidence=confidence)

        # --- 3) search start time and cell duration ------------------------
        # A centred 6-cell range window becomes "active" roughly 2.5-3 cells
        # before the true first cell edge, and camera exposure can delay the
        # visible edge.  The window below covers all of these cases.
        start_lo_offset = -0.5 * cell
        start_hi_offset = 5.5 * cell
        start_step = cell / 12.0

        for onset_idx in onset_indices:
            t_onset = float(grid[onset_idx])
            s_lo = t_onset + start_lo_offset
            s_hi = t_onset + start_hi_offset
            starts = np.arange(s_lo, s_hi + start_step * 0.5, start_step)
            if starts.size == 0:
                continue

            for mult in multipliers:
                d = cell * float(mult)
                # Quick rejection for starts that are too close to the end of
                # the buffer to hold even preamble + sync + header.
                last_start = grid[-1] - 60.0 * d
                cand_starts = starts[starts <= last_start]
                if cand_starts.size == 0:
                    continue

                # Evaluate preamble cells for all candidate starts at once.
                k = np.arange(int(self._preamble.size), dtype=np.float64)
                pos = (cand_starts[:, None, None] - grid[0] + (k[None, :, None] + _CELL_FRACTIONS[None, None, :]) * d) / granularity
                samples = np.interp(pos.ravel(), grid_index, y).reshape(cand_starts.size, k.size, _CELL_FRACTIONS.size)
                cell_means = samples.mean(axis=2)
                matches = np.count_nonzero((cell_means > 0.0) == self._preamble[None, :], axis=1)
                margin = np.abs(cell_means).mean(axis=1)
                passing = np.flatnonzero((matches >= self._min_preamble_matches) & (margin >= 0.30))
                if passing.size == 0:
                    continue

                # Full verification for the few candidates that look promising.
                for j in passing:
                    result = self._verify_candidate(float(cand_starts[j]), d, grid[0], grid[-1], granularity, grid_index, y)
                    if result.ok:
                        return result
                    if result.error_code in (ERR_CRC, ERR_FRAMING, ERR_ENCODING, ERR_WEAK_SIGNAL):
                        remember(result.error_code, result.confidence)

        if best_failure is not None:
            return best_failure
        return _failure(ERR_NO_FRAME, modulation_seen=True)

    # -------------------------------------------------------------- internals
    def _verify_candidate(
        self,
        start_s: float,
        d: float,
        grid_t0: float,
        grid_t1: float,
        granularity: float,
        grid_index: np.ndarray,
        y: np.ndarray,
    ) -> LightDecodeResult:
        """Check SYNC, remove stuffing and verify the frame for one alignment."""
        cells_available = int(np.floor((grid_t1 - start_s) / d))
        if cells_available < 48:
            return _failure(ERR_FRAMING, modulation_seen=True)
        n_cells = min(cells_available, 32 + self._stuffed_capacity)
        kk = np.arange(n_cells, dtype=np.float64)
        pos = (start_s - grid_t0 + (kk[:, None] + _CELL_FRACTIONS[None, :]) * d) / granularity
        cc = np.interp(pos.ravel(), grid_index, y).reshape(n_cells, _CELL_FRACTIONS.size).mean(axis=1)
        bits = cc > 0.0

        # SYNC must match exactly.
        if not np.array_equal(bits[16:32], self._sync_bits):
            return _failure(ERR_FRAMING, modulation_seen=True)

        # Unstuff only the first 16 data bits to learn the payload length, then
        # unstuff exactly the bits that belong to this frame.  Cells after the
        # frame (dark tail, background) must not be checked against the
        # stuffing rule.
        length_bits, ok_len, _ = unstuff_bits(bits[32:], self._stuff_after, max_data_bits=16)
        if not ok_len or length_bits.size < 16:
            return _failure(ERR_FRAMING, modulation_seen=True)
        length = int.from_bytes(protocol.bits_to_bytes(length_bits), "big")
        if not (protocol.MIN_PAYLOAD <= length <= protocol.MAX_PAYLOAD):
            return _failure(ERR_FRAMING, modulation_seen=True)
        needed = 16 + 8 * length + 16
        data_bits, stuffing_ok, consumed = unstuff_bits(bits[32:], self._stuff_after, max_data_bits=needed)
        if not stuffing_ok or data_bits.size < needed:
            return _failure(ERR_FRAMING, modulation_seen=True)

        frame_bytes = protocol.bits_to_bytes(data_bits[:needed])
        parsed = protocol.parse_frame(frame_bytes)
        confidence = float(np.abs(cc[16: 32 + consumed]).mean()) if consumed > 0 else 0.0
        if not parsed.ok:
            if parsed.error_code == protocol.ERR_ENCODING:
                code = ERR_ENCODING
            elif parsed.error_code == protocol.ERR_CRC:
                code = ERR_CRC
            else:
                code = ERR_FRAMING
            return _failure(code, modulation_seen=True, confidence=confidence)
        if confidence < self.min_confidence:
            return _failure(ERR_WEAK_SIGNAL, modulation_seen=True, confidence=confidence)

        return LightDecodeResult(
            ok=True,
            text=parsed.payload.decode("utf-8"),
            payload=parsed.payload,
            start_s=start_s,
            cell_s=d,
            confidence=confidence,
            modulation_seen=True,
            cells_used=32 + consumed,
        )

    @staticmethod
    def _odd_window(cell_count: float, cell_s: float, granularity: float) -> int:
        """Window length in grid samples (odd, so the filter is centred)."""
        w = int(round(cell_count * cell_s / granularity))
        if w % 2 == 0:
            w += 1
        return max(3, w)

    @staticmethod
    def _sanitise(times: Sequence[float], values: Sequence[float]):
        t = np.asarray(times, dtype=np.float64).ravel()
        v = np.asarray(values, dtype=np.float64).ravel()
        n = min(t.size, v.size)
        if n < 6:
            return None, None
        t, v = t[:n], v[:n]
        good = np.isfinite(t) & np.isfinite(v)
        t, v = t[good], v[good]
        if t.size < 6:
            return None, None
        order = np.argsort(t, kind="mergesort")
        t, v = t[order], v[order]
        keep = np.concatenate(([True], np.diff(t) > 1e-9))
        t, v = t[keep], v[keep]
        if t.size < 6:
            return None, None
        return t, v
