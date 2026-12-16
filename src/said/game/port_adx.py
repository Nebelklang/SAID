"""Narrow CRI ADX type 3 speech codec, using the MultimediaWiki ADX ADPCM convention.

Only standalone v3/v4 streams with zero initial history and no loop metadata.
Both paths use the same Q12 predictor, scale word plus one and clipped history.
"""

import math
import struct
from typing import NamedTuple


class _Format(NamedTuple):
    rate: int
    channels: int
    frames: int
    start: int
    stop: int
    c1: int
    c2: int


def _parse(data: bytes) -> _Format:
    if not isinstance(data, bytes) or len(data) < 26:
        raise ValueError("ADX: expected a complete bytes header")
    magic, offset, mode, size, bits, channels, rate, frames, cutoff, version, flags = (
        struct.unpack_from(">HHBBBBIIHBB", data)
    )
    if magic != 0x8000 or (mode, size, bits) != (3, 18, 4):
        raise ValueError("ADX: expected type 3, 18-byte blocks and 4-bit samples")
    if version not in (3, 4) or flags:
        raise ValueError("ADX: unsupported version, flags or encryption")
    if channels not in (1, 2) or not frames or not 8000 <= rate <= 96000:
        raise ValueError("ADX: unsupported channel count, frame count or rate")
    if not 0 < 2 * cutoff < rate:
        raise ValueError("ADX: invalid high-pass cutoff")
    start = offset + 4
    minimum = 26 if version == 3 else 38
    if not minimum <= start <= len(data) or data[start-6:start] != b"(c)CRI":
        raise ValueError("ADX: invalid header size or missing CRI signature")
    if any(data[20:start-6]):
        raise ValueError("ADX: loops, nonzero history or header extensions unsupported")
    stop = start + ((frames + 31) // 32) * channels * size
    if len(data) < stop + 18 or data[stop:stop+2] != b"\x80\x01":
        raise ValueError("ADX: truncated stream or missing final block")
    padding = int.from_bytes(data[stop+2:stop+4], "big")
    if stop + 4 + padding != len(data) or any(data[stop+4:]):
        raise ValueError("ADX: invalid footer padding or extra data")
    if any(data[i] >= 0x20 for i in range(start, stop, size)):
        raise ValueError("ADX: invalid scale or unsupported block flags")

    root = math.sqrt(2)
    a = root - math.cos(math.tau * cutoff / rate)
    b = root - 1
    pole = (a - math.sqrt((a - b) * (a + b))) / b
    return _Format(rate, channels, frames, start, stop,
                   math.floor(8192 * pole), math.floor(-4096 * pole * pole))


def inspect_adx(data: bytes) -> dict:
    """Validate the entire stream and return sample frames per channel."""
    fmt = _parse(data)
    return dict(rate=fmt.rate, channels=fmt.channels, frames=fmt.frames)


def _predict(fmt, recent, older):
    return (fmt.c1 * recent + fmt.c2 * older) >> 12


def _clip(n):
    return min(32767, max(-32768, n))


def _blocks(fmt, channel):
    for base in range(0, fmt.frames, 32):
        pos = fmt.start + 18 * ((base // 32) * fmt.channels + channel)
        yield pos, 2 * (base * fmt.channels + channel), min(32, fmt.frames - base)


def decode_adx(data: bytes) -> bytes:
    """Decode exactly the declared frames as interleaved little-endian PCM16."""
    fmt = _parse(data)
    pcm = bytearray(2 * fmt.frames * fmt.channels)
    for channel in range(fmt.channels):
        recent = older = 0
        for pos, index, count in _blocks(fmt, channel):
            step = 1 + int.from_bytes(data[pos:pos+2], "big")
            for i in range(count):
                pair = data[pos + 2 + i // 2]
                code = pair & 15 if i & 1 else pair >> 4
                delta = (code if code < 8 else code - 16) * step
                recent, older = _clip(_predict(fmt, recent, older) + delta), recent
                struct.pack_into("<h", pcm, index, recent)
                index += 2 * fmt.channels
    return bytes(pcm)


def _step(fmt, samples, recent, older):
    # Approximate the required step with unquantized history. Signed codes
    # cover -8 to +7, so the two sides have different headroom.
    step = 1
    for sample in samples:
        error = sample - _predict(fmt, recent, older)
        step = max(step, (error + 6) // 7, (7 - error) // 8)
        recent, older = sample, recent
    return min(8192, step)


def encode_adx(template: bytes, pcm: bytes) -> bytes:
    """Replace only the ADPCM payload, preserving sample count and container."""
    fmt = _parse(template)
    if not isinstance(pcm, bytes) or len(pcm) != fmt.frames * fmt.channels * 2:
        raise ValueError("ADX: expected matching interleaved PCM16LE bytes")
    result = bytearray(template)
    for channel in range(fmt.channels):
        recent = older = 0
        for pos, index, count in _blocks(fmt, channel):
            samples = [struct.unpack_from("<h", pcm, index + 2 * fmt.channels * i)[0]
                       for i in range(count)]
            step = _step(fmt, samples, recent, older)
            block = bytearray(18)
            struct.pack_into(">H", block, 0, step - 1)
            for i, sample in enumerate(samples):
                predicted = _predict(fmt, recent, older)
                code = (sample - predicted + step // 2) // step
                code = min(7, max(-8, code))
                block[2 + i // 2] |= (code & 15) << (0 if i & 1 else 4)
                # Feedback must match what the decoder will actually reconstruct.
                recent, older = _clip(predicted + code * step), recent
            result[pos:pos+18] = block
    return bytes(result)
