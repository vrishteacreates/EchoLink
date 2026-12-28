"""EchoLink link-layer protocol (shared by the sound and light modems).

Frame layout (all multi-byte integers are big-endian)::

    +--------+---------+---------+------------------+---------+
    | SYNC   | LENGTH  | LENGTH  | PAYLOAD (UTF-8)  | CRC-16  |
    | 2 B    | high    | low     | N bytes          | 2 B     |
    +--------+---------+---------+------------------+---------+

* ``SYNC``    - fixed 16-bit marker ``0xD391`` that lets a receiver find the
                start of a frame inside arbitrary captured audio / video.
* ``LENGTH``  - number of payload bytes, 1..MAX_PAYLOAD.
* ``PAYLOAD`` - the user's text encoded as UTF-8 (so any Unicode text works).
* ``CRC-16``  - CRC-16/CCITT-FALSE over LENGTH + PAYLOAD.

Before the SYNC marker the transmitter sends a known preamble of alternating
bits.  The audio modem uses 32 preamble bits (16 x "10"), the light modem
16 cells.  Each physical layer converts the bytes to bits LSB-first.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

from .checksum import crc16_ccitt

# ----------------------------------------------------------------------------
# Protocol constants
# ----------------------------------------------------------------------------
SYNC_WORD = 0xD391
SYNC_BYTES = SYNC_WORD.to_bytes(2, "big")          # b"\xd3\x91"
LENGTH_BYTES = 2
CRC_BYTES = 2
HEADER_BYTES = LENGTH_BYTES                        # length field
FRAME_OVERHEAD = LENGTH_BYTES + CRC_BYTES          # bytes added around payload
MAX_PAYLOAD = 512                                  # bytes of UTF-8 text per message
MIN_PAYLOAD = 1

# Error codes returned in ParseResult.error_code
ERR_NONE = ""
ERR_TOO_SHORT = "too_short"
ERR_LENGTH = "length"
ERR_TRUNCATED = "truncated"
ERR_CRC = "crc"
ERR_ENCODING = "encoding"

ERROR_MESSAGES = {
    ERR_TOO_SHORT: "Frame is too short to contain a valid EchoLink message.",
    ERR_LENGTH: "Frame length field is invalid (must be 1..{max} bytes).",
    ERR_TRUNCATED: "Frame is incomplete - some bits or bytes are missing.",
    ERR_CRC: "CRC checksum mismatch - the message was corrupted in transit.",
    ERR_ENCODING: "Payload is not valid UTF-8 text.",
}


@dataclass
class ParseResult:
    """Result of parsing a byte-level frame."""

    ok: bool
    payload: bytes = b""
    error_code: str = ERR_NONE
    error_message: str = ""

    def text(self) -> str:
        """Return the decoded UTF-8 text of a successful parse."""
        if not self.ok:
            return ""
        return self.payload.decode("utf-8")


# ----------------------------------------------------------------------------
# Text <-> payload helpers
# ----------------------------------------------------------------------------
def text_to_payload(text: str) -> bytes:
    """Validate user text and encode it as UTF-8 payload bytes.

    Raises ValueError with a beginner-friendly message when the text cannot
    be sent (empty, too long for one frame, or not a string).
    """
    if not isinstance(text, str):
        raise ValueError("Message must be text.")
    if text == "":
        raise ValueError("Type a message before sending.")
    payload = text.encode("utf-8")
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(
            f"Message is too long: {len(payload)} bytes of UTF-8, "
            f"the limit is {MAX_PAYLOAD} bytes (about {MAX_PAYLOAD} ASCII characters)."
        )
    return payload


# ----------------------------------------------------------------------------
# Byte-level frame
# ----------------------------------------------------------------------------
def build_frame(payload: bytes) -> bytes:
    """Wrap payload bytes into ``LENGTH | PAYLOAD | CRC``."""
    if not (MIN_PAYLOAD <= len(payload) <= MAX_PAYLOAD):
        raise ValueError(f"Payload length must be {MIN_PAYLOAD}..{MAX_PAYLOAD} bytes.")
    body = len(payload).to_bytes(LENGTH_BYTES, "big") + bytes(payload)
    crc = crc16_ccitt(body).to_bytes(CRC_BYTES, "big")
    return body + crc


def parse_frame(frame: bytes) -> ParseResult:
    """Validate a complete ``LENGTH | PAYLOAD | CRC`` frame and extract text.

    The checks are deliberately ordered from cheap structural checks to the
    CRC and finally UTF-8 decoding so the receiver can explain *why* a frame
    was rejected.
    """
    if len(frame) < FRAME_OVERHEAD + MIN_PAYLOAD:
        return ParseResult(False, error_code=ERR_TOO_SHORT, error_message=ERROR_MESSAGES[ERR_TOO_SHORT])

    length = int.from_bytes(frame[:LENGTH_BYTES], "big")
    if not (MIN_PAYLOAD <= length <= MAX_PAYLOAD):
        return ParseResult(
            False,
            error_code=ERR_LENGTH,
            error_message=ERROR_MESSAGES[ERR_LENGTH].format(max=MAX_PAYLOAD),
        )

    expected_len = FRAME_OVERHEAD + length
    if len(frame) < expected_len:
        return ParseResult(False, error_code=ERR_TRUNCATED, error_message=ERROR_MESSAGES[ERR_TRUNCATED])

    body = frame[:HEADER_BYTES + length]
    received_crc = int.from_bytes(frame[HEADER_BYTES + length:expected_len], "big")
    if crc16_ccitt(body) != received_crc:
        return ParseResult(False, error_code=ERR_CRC, error_message=ERROR_MESSAGES[ERR_CRC])

    payload = bytes(body[HEADER_BYTES:])
    try:
        payload.decode("utf-8")
    except UnicodeDecodeError:
        return ParseResult(False, payload=payload, error_code=ERR_ENCODING, error_message=ERROR_MESSAGES[ERR_ENCODING])

    return ParseResult(True, payload=payload)


# ----------------------------------------------------------------------------
# Bit helpers (LSB-first within every byte)
# ----------------------------------------------------------------------------
def bytes_to_bits(data: bytes | bytearray | Sequence[int]) -> np.ndarray:
    """Convert bytes to a boolean array, least-significant bit first.

    The same convention is used by every EchoLink modem and by the tests, so
    ``bits_to_bytes(bytes_to_bits(x)) == x`` always holds.
    """
    raw = np.frombuffer(bytes(data), dtype=np.uint8)
    return np.unpackbits(raw, bitorder="little").astype(bool)


def bits_to_bytes(bits: Iterable[bool] | np.ndarray) -> bytes:
    """Inverse of :func:`bytes_to_bits` (trailing partial byte is zero padded)."""
    arr = np.asarray(list(bits) if not isinstance(bits, np.ndarray) else bits, dtype=np.uint8)
    if arr.size == 0:
        return b""
    pad = (-arr.size) % 8
    if pad:
        arr = np.concatenate([arr, np.zeros(pad, dtype=np.uint8)])
    return np.packbits(arr, bitorder="little").tobytes()


def alternating_preamble(n_bits: int) -> np.ndarray:
    """Return ``n_bits`` alternating bits ``1,0,1,0,...`` (rounded up to even)."""
    n = max(2, int(n_bits) + (int(n_bits) % 2))
    return (np.arange(n) % 2 == 0)


def frame_to_bits(payload: bytes) -> np.ndarray:
    """Return ``SYNC | LENGTH | PAYLOAD | CRC`` as bits (LSB-first per byte)."""
    return bytes_to_bits(SYNC_BYTES + build_frame(payload))


def bits_to_frame(bits: Sequence[bool] | np.ndarray) -> bytes:
    """Convert a bit sequence (starting at SYNC) back to bytes."""
    return bits_to_bytes(bits)


def describe_frame(payload: bytes) -> dict:
    """Return a small dictionary describing a frame, used by the visualizer."""
    frame = build_frame(payload)
    return {
        "payload_len": len(payload),
        "frame_len": len(frame),
        "frame_bytes": frame,
        "crc": crc16_ccitt(frame[:-CRC_BYTES]),
        "bit_count": len(frame) * 8 + len(SYNC_BYTES) * 8,
    }
