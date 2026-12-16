"""Reversible sample marker for rendered WAVs. The compressed record stays in RIFF.

The low bits alone are not evidence of origin. Both the token and the restored
file digest must match the record. Transcoding need not preserve either.
"""
import hashlib
import math
import struct
import sys
from typing import NamedTuple

from said.review.audio import WAVE_FORMAT_IEEE_FLOAT, _wave_parts

from .render_mark import MAX_PACKED, make_record, verify_record


_HEADER = struct.Struct("<4sB12sI")
_CHUNK = b"sAID"
_MAGIC = b"SWM1"
_PAD_ADDED = 0x80
_MODES = ("too_short", "silent", "embedded")
_TOKEN_BYTES = 12


class _Layout(NamedTuple):
    positions: list[int]
    mode: int
    marker: tuple[int, int] | None


def _layout(data: bytes) -> _Layout:
    # Some WAV writers omit the pad on a final odd-size chunk. Normalize only
    # for the shared strict parser and retain the original length for hashing.
    if not isinstance(data, bytes) or len(data) < 12 or int.from_bytes(data[4:8], "little") + 8 != len(data):
        raise ValueError("invalid_wav")
    raw = data
    if len(data) % 2:
        if len(data) - 7 > 0xffffffff:
            raise ValueError("invalid_wav")
        raw = data[:4] + struct.pack("<I", len(data) - 7) + data[8:] + b"\0"
    chunks = []
    try:
        tag, _, _, bits, _, samples = _wave_parts(memoryview(raw), strict=True, chunks=chunks)
    except (ValueError, struct.error) as error:
        raise ValueError("invalid_wav") from error
    _, last, size = chunks[-1]
    if last + size > len(data) or not samples:
        raise ValueError("invalid_wav")
    floating = tag == WAVE_FORMAT_IEEE_FLOAT
    if not ((tag == 1 and bits in (16, 24, 32)) or (floating and bits == 32)):
        raise ValueError("unsupported_wav")
    markers = [(offset, size) for name, offset, size in chunks if name == _CHUNK]
    if len(markers) > 1:
        raise ValueError("invalid_mark")
    if len(chunks) == 4096 and not markers:
        raise ValueError("unsupported_wav")
    start = next(offset for name, offset, _ in chunks if name == b"data")
    marker = markers[0] if markers else None
    if data.count(0, start, start + len(samples)) == len(samples):
        return _Layout([], 1, marker)
    if floating:
        # Check the tail as well, even when all token bits fit in the first block.
        values = (samples.cast("f") if sys.byteorder == "little"
                  else (value for value, in struct.iter_unpack("<f", samples)))
        if not all(map(math.isfinite, values)):
            raise ValueError("invalid_wav")
    positions = []
    width = bits // 8
    sign = 1 << (bits - 1)
    silent = True
    for offset in range(0, len(samples), width):
        word = int.from_bytes(samples[offset:offset+width], "little")
        if floating:
            magnitude = word & 0x7fffffff
            if magnitude:
                silent = False
            # Do not touch signed zeros, subnormals, full scale or overloads.
            eligible = 0x00800000 <= magnitude < 0x3f800000
        else:
            if word:
                silent = False
            # Test pairs together so every position survives toggling its LSB.
            eligible = (word & ~1) not in (0, sign, sign - 2)
        if eligible:
            positions.append(start + offset)
            if len(positions) == 8 * _TOKEN_BYTES:
                return _Layout(positions, 2, marker)
    return _Layout([], int(silent), marker)


def _extract(data, positions):
    value = bytearray(_TOKEN_BYTES)
    for i, pos in enumerate(positions):
        value[i // 8] |= (data[pos] & 1) << (i % 8)
    return bytes(value)


def _replace(data, positions, value):
    for i, pos in enumerate(positions):
        data[pos] = (data[pos] & 0xfe) | ((value[i // 8] >> (i % 8)) & 1)


def read_signal(data: bytes) -> bytes | None:
    """Extract a candidate even if metadata was stripped. Never authenticates it."""
    layout = _layout(data)
    return _extract(data, layout.positions) if layout.positions else None


def mark_wav(data: bytes, settings: dict) -> bytes:
    layout = _layout(data)
    if layout.marker:
        raise ValueError("already_marked")
    token, packed = make_record(settings, hashlib.sha256(data).hexdigest(), "wav")
    if len(token) != _TOKEN_BYTES or not packed:
        raise ValueError("invalid_mark")
    mode = layout.mode | (_PAD_ADDED if len(data) % 2 else 0)
    undo = _extract(data, layout.positions) if layout.positions else b""
    size = _HEADER.size + len(packed) + len(undo)
    riff_size = len(data) + len(data) % 2 + size + size % 2
    if riff_size > 0xffffffff:
        raise ValueError("unsupported_wav")
    result = bytearray(data)
    _replace(result, layout.positions, token)
    if mode & _PAD_ADDED:
        result.append(0)
    result.extend(struct.pack("<4sI", _CHUNK, size))
    result.extend(_HEADER.pack(_MAGIC, mode, token, len(packed)))
    result.extend(packed)
    result.extend(undo)
    if size % 2:
        result.append(0)
    struct.pack_into("<I", result, 4, riff_size)
    return bytes(result)


def _verify(data: bytes):
    layout = _layout(data)
    if layout.marker is None:
        raise ValueError("unmarked")
    offset, size = layout.marker
    end = offset + size
    if size < _HEADER.size or end + size % 2 != len(data) or (size % 2 and data[end]):
        raise ValueError("invalid_mark")
    magic, mode, token, count = _HEADER.unpack_from(data, offset)
    packed_at = offset + _HEADER.size
    undo_at = packed_at + count
    if (magic != _MAGIC or (mode & ~_PAD_ADDED) != layout.mode or not 1 <= count <= MAX_PACKED
            or end - undo_at != (_TOKEN_BYTES if layout.positions else 0)):
        raise ValueError("invalid_mark")
    if layout.positions and _extract(data, layout.positions) != token:
        raise ValueError("signal_mismatch")
    record = verify_record(token, data[packed_at:undo_at])
    if record.get("kind") != "wav":
        raise ValueError("invalid_mark")
    original_size = offset - 8
    if mode & _PAD_ADDED:
        original_size -= 1
        if data[original_size]:
            raise ValueError("invalid_mark")
    original = bytearray(memoryview(data)[:original_size])
    _replace(original, layout.positions, data[undo_at:end])
    struct.pack_into("<I", original, 4, original_size - 8)
    if hashlib.sha256(original).hexdigest() != record.get("content_sha256"):
        raise ValueError("content_mismatch")
    return {**record, "signal": _MODES[layout.mode]}, original


def read_wav(data: bytes) -> dict:
    """Verify the embedded record and original WAV, including ancillary chunks."""
    return _verify(data)[0]


def restore_wav(data: bytes) -> bytes:
    """Restore the exact input only after verifying the complete record."""
    return bytes(_verify(data)[1])
