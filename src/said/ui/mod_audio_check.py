"""Read-only sample peak hints for one explicitly selected mod voice take."""
import io
import math
import os
import struct
from pathlib import Path

from said.core.pack_catalog import plain_path
from said.game.port_audio import MAX_SAMPLES
from said.review.audio import WAVE_FORMAT_IEEE_FLOAT, _wave_parts
from said.review.files import _identity

MAX_BYTES = 32 * 1024 * 1024


def _layout(stream, size):
    kind, length, form = struct.unpack("<4sI4s", stream.read(12))
    if kind != b"RIFF" or form != b"WAVE" or length + 8 != size:
        raise ValueError
    fmt = data = None
    for _ in range(128):
        if stream.tell() == size:
            break
        name, length = struct.unpack("<4sI", stream.read(8))
        end = stream.tell() + length
        if end > size:
            raise ValueError
        if name == b"fmt ":
            if fmt is not None or not 16 <= length <= 256:
                raise ValueError
            fmt = stream.read(length)
        elif name == b"data":
            if data is not None or not length:
                raise ValueError
            data = stream.tell(), length
        stream.seek(end + (length % 2 if end < size else 0))
    if stream.tell() != size or fmt is None or data is None:
        raise ValueError
    # Reuse the reviewer's format and extensible-header checks with an empty
    # payload. Validate the real data span separately, without buffering it.
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + bytes(len(fmt) % 2) + b"data\0\0\0\0"
    tag, channels, rate, bits, _, _ = _wave_parts(
        b"RIFF" + struct.pack("<I", len(body)) + body, strict=True)
    if not ((tag == 1 and bits in (8, 16, 24, 32)) or
            (tag == WAVE_FORMAT_IEEE_FLOAT and bits in (32, 64))):
        raise ValueError
    offset, length = data
    width = bits // 8
    if length % (width * channels) or length // width > MAX_SAMPLES:
        raise ValueError
    stream.seek(offset)
    return tag, channels, rate, bits, length // width


def _peak(stream, tag, bits, count):
    floating = tag == WAVE_FORMAT_IEEE_FLOAT
    scale = 1 if floating else 1 << (bits - 1)
    ceiling = 1 if floating else scale - 1
    code = {32: "f", 64: "d"}[bits] if floating else {16: "h", 32: "i"}.get(bits)
    low = high = 0
    while count:
        n = min(count, 8192)
        block = stream.read(n * (bits // 8))
        if len(block) != n * (bits // 8):
            raise ValueError
        if bits == 8:
            low, high = min(low, min(block) - 128), max(high, max(block) - 128)
        else:
            if bits == 24:
                values = [int.from_bytes(block[i:i+3], "little", signed=True)
                          for i in range(0, len(block), 3)]
            else:
                values = struct.unpack(f"<{n}{code}", block)
            if floating and not all(map(math.isfinite, values)):
                raise ValueError
            low, high = min(low, min(values)), max(high, max(values))
        count -= n
    return max(-low, high) / scale, low <= -scale or high >= ceiling


def _inspect(stream, size):
    """Whole-take sample peak across channels. No loudness or performance judgement."""
    tag, channels, rate, bits, count = _layout(stream, size)
    peak, at_limit = _peak(stream, tag, bits, count)
    db = 20 * math.log10(peak) if peak else None
    flags = ["silent"] if not peak else ["full_scale"] if at_limit else ["quiet"] if db <= -36 else []
    return dict(flags=flags, rate=rate, channels=channels, frames=count // channels,
                peak_dbfs=round(db, 3) if db is not None else None)


def _unchecked():
    return dict(flags=["unchecked"], rate=None, channels=None, frames=None, peak_dbfs=None)


def inspect_voice_bytes(raw: bytes) -> dict:
    """Use only the WAV supplied by the caller after verifying its project binding."""
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        return _unchecked()
    try:
        with io.BytesIO(raw) as stream:
            return _inspect(stream, len(raw))
    except (OSError, ValueError, struct.error):
        return _unchecked()


def inspect_voice(path: Path) -> dict:
    """Read one explicitly bound file, including its last block, or return unchecked."""
    try:
        before = _identity(plain_path(path))
        if before[2] > MAX_BYTES:
            raise ValueError
        with path.open("rb") as stream:
            opened = _identity(os.fstat(stream.fileno()))
            if opened[:4] != before[:4]:
                raise ValueError
            result = _inspect(stream, opened[2])
            if opened != _identity(os.fstat(stream.fileno())) or before != _identity(plain_path(path)):
                raise ValueError
            return result
    except (OSError, ValueError, struct.error):
        return _unchecked()
