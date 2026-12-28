"""Unit tests for the shared EchoLink frame protocol and bit helpers."""

import numpy as np
import pytest

from core import protocol
from core.checksum import crc16_ccitt


def test_constants():
    assert protocol.SYNC_BYTES == b"\xd3\x91"
    assert len(protocol.SYNC_BYTES) == 2
    assert protocol.FRAME_OVERHEAD == 4


@pytest.mark.parametrize(
    "payload",
    [
        b"Good Morning",
        b"a",
        b"Hello, World! 1234567890 ... --- ??? ***",
        "Café ☕ déjà vu".encode("utf-8"),
        "🚀🔥✨ emoji".encode("utf-8"),
        b"\x00\x01\x02 control bytes",
        b"A" * protocol.MAX_PAYLOAD,
    ],
)
def test_frame_roundtrip(payload):
    frame = protocol.build_frame(payload)
    assert len(frame) == len(payload) + protocol.FRAME_OVERHEAD
    result = protocol.parse_frame(frame)
    assert result.ok
    assert result.payload == payload
    assert result.error_code == ""
    assert result.text() == payload.decode("utf-8")


def test_length_and_crc_layout():
    payload = b"Hi"
    frame = protocol.build_frame(payload)
    assert frame[:2] == b"\x00\x02"
    assert frame[2:4] == payload
    assert int.from_bytes(frame[4:6], "big") == crc16_ccitt(frame[:4])


def test_corrupted_payload_is_rejected_with_crc_error():
    frame = bytearray(protocol.build_frame(b"Good Morning"))
    frame[5] ^= 0x01
    result = protocol.parse_frame(bytes(frame))
    assert not result.ok
    assert result.error_code == protocol.ERR_CRC
    assert "CRC" in result.error_message


def test_corrupted_crc_is_rejected():
    frame = bytearray(protocol.build_frame(b"abc"))
    frame[-1] ^= 0xFF
    result = protocol.parse_frame(bytes(frame))
    assert not result.ok and result.error_code == protocol.ERR_CRC


def test_invalid_lengths():
    assert protocol.parse_frame(b"").error_code == protocol.ERR_TOO_SHORT
    assert protocol.parse_frame(b"\x00").error_code == protocol.ERR_TOO_SHORT
    # Length 0 is not allowed (frame is long enough that "too short" does not apply).
    zero_body = b"\x00\x00" + b"x"
    zero_len = zero_body + crc16_ccitt(zero_body).to_bytes(2, "big")
    assert protocol.parse_frame(zero_len).error_code == protocol.ERR_LENGTH
    # Length above the maximum is not allowed.
    too_big = (protocol.MAX_PAYLOAD + 1).to_bytes(2, "big") + b"x" * 10
    assert protocol.parse_frame(too_big).error_code == protocol.ERR_LENGTH


def test_truncated_frame_is_rejected():
    frame = protocol.build_frame(b"Hello World")
    result = protocol.parse_frame(frame[:-3])
    assert not result.ok and result.error_code == protocol.ERR_TRUNCATED


def test_invalid_utf8_with_valid_crc():
    bad = b"\xff\xfe\xfd"
    frame = len(bad).to_bytes(2, "big") + bad + crc16_ccitt(len(bad).to_bytes(2, "big") + bad).to_bytes(2, "big")
    result = protocol.parse_frame(frame)
    assert not result.ok
    assert result.error_code == protocol.ERR_ENCODING


def test_text_to_payload_validation():
    with pytest.raises(ValueError, match="Type a message"):
        protocol.text_to_payload("")
    with pytest.raises(ValueError, match="too long"):
        protocol.text_to_payload("é" * (protocol.MAX_PAYLOAD // 2 + 1))
    # Multi-byte characters count by their UTF-8 byte length.
    assert protocol.text_to_payload("é" * (protocol.MAX_PAYLOAD // 2)) == ("é" * (protocol.MAX_PAYLOAD // 2)).encode()


def test_bit_order_lsb_first():
    assert protocol.bytes_to_bits(b"\x01").tolist() == [True, False, False, False, False, False, False, False]
    assert protocol.bytes_to_bits(b"\x80").tolist() == [False] * 7 + [True]
    assert protocol.bytes_to_bits(b"\xd3").tolist() == [1, 1, 0, 0, 1, 0, 1, 1]


@pytest.mark.parametrize("data", [b"", b"\x00", b"EchoLink", bytes(range(256))])
def test_bits_roundtrip(data):
    bits = protocol.bytes_to_bits(data)
    assert len(bits) == 8 * len(data)
    assert protocol.bits_to_bytes(bits) == data


def test_alternating_preamble():
    p = protocol.alternating_preamble(32)
    assert len(p) == 32
    assert p.tolist() == [1, 0] * 16
    assert len(protocol.alternating_preamble(17)) == 18


def test_describe_frame():
    info = protocol.describe_frame(b"Hello")
    assert info["payload_len"] == 5
    assert info["frame_len"] == 9
    assert info["bit_count"] == (2 + 9) * 8
    assert info["crc"] == crc16_ccitt(info["frame_bytes"][:-2])
