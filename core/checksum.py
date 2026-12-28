"""Error-detection checksum used by the EchoLink protocol.

EchoLink uses CRC-16/CCITT-FALSE:

* polynomial 0x1021 (x^16 + x^12 + x^5 + 1)
* initial value 0xFFFF
* no input / output reflection
* no final XOR

The reference check value for the ASCII string ``b"123456789"`` is ``0x29B1``.
Two independent implementations are provided: a table-driven one used in
production and a bit-by-bit one used by the unit tests as a reference.
"""

from __future__ import annotations

POLY = 0x1021
INIT = 0xFFFF
CHECK_VALUE = 0x29B1


def _make_table() -> tuple[int, ...]:
    """Pre-compute the 256-entry lookup table for the fast implementation."""
    table = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ POLY) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
        table.append(crc)
    return tuple(table)


_CRC_TABLE = _make_table()


def crc16_ccitt(data: bytes | bytearray | memoryview, init: int = INIT) -> int:
    """Return the CRC-16/CCITT-FALSE checksum of ``data`` as an int (0..65535)."""
    crc = init & 0xFFFF
    for byte in bytes(data):
        crc = ((crc << 8) & 0xFFFF) ^ _CRC_TABLE[((crc >> 8) ^ byte) & 0xFF]
    return crc


def crc16_ccitt_reference(data: bytes | bytearray | memoryview) -> int:
    """Slow bit-by-bit reference implementation (kept for tests and teaching)."""
    crc = INIT
    for byte in bytes(data):
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ POLY) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def crc16_bytes(data: bytes | bytearray | memoryview) -> bytes:
    """Return the CRC as two big-endian bytes."""
    return crc16_ccitt(data).to_bytes(2, "big")


def verify_crc16(data: bytes | bytearray | memoryview, expected: int) -> bool:
    """Return True when ``expected`` equals the CRC of ``data``."""
    return crc16_ccitt(data) == (expected & 0xFFFF)
