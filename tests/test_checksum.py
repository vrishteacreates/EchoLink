"""Unit tests for the CRC-16/CCITT-FALSE checksum."""

import pytest

from core.checksum import (
    CHECK_VALUE,
    crc16_bytes,
    crc16_ccitt,
    crc16_ccitt_reference,
    verify_crc16,
)


def test_reference_vector():
    # The standard check value for CRC-16/CCITT-FALSE.
    assert crc16_ccitt(b"123456789") == CHECK_VALUE == 0x29B1


def test_empty_input():
    assert crc16_ccitt(b"") == 0xFFFF


@pytest.mark.parametrize(
    "data",
    [b"", b"\x00", b"\xff", b"EchoLink", b"Good Morning", bytes(range(256)), "héllo ✓".encode("utf-8")],
)
def test_fast_matches_reference(data):
    assert crc16_ccitt(data) == crc16_ccitt_reference(data)


def test_single_bit_errors_are_detected():
    base = b"EchoLink offline message"
    crc = crc16_ccitt(base)
    for index in range(len(base)):
        for bit in (0x01, 0x80):
            corrupted = bytearray(base)
            corrupted[index] ^= bit
            assert crc16_ccitt(bytes(corrupted)) != crc


def test_crc_bytes_and_verify():
    data = b"payload"
    raw = crc16_bytes(data)
    assert len(raw) == 2
    assert raw == crc16_ccitt(data).to_bytes(2, "big")
    assert verify_crc16(data, int.from_bytes(raw, "big"))
    assert not verify_crc16(data, int.from_bytes(raw, "big") ^ 1)
