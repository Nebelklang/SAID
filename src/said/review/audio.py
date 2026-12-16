"""Small RIFF adapter: never serve tags or alter the sample grid or gain."""
from __future__ import annotations

import array
import hashlib
import io
import math
import struct
import sys
from pathlib import Path

from .files import read_stable_bytes


WAVE_FORMAT_EXTENSIBLE = 0xfffe
WAVE_FORMAT_IEEE_FLOAT = 3
SUBFORMAT_TAIL = bytes.fromhex("000000001000800000aa00389b71")


def read_audio(path: Path, *, include_file_sha256: bool = False) -> tuple[dict, bytes]:
    """Return identity and a tag-free FLOAT WAV, retaining interleaved channels.

    Identity v1 is SHA256(u32le sample rate + u32le channels + f32le samples).
    Container timestamps and tags intentionally do not participate. File path and
    any declared channel mask are separate fields of the comparison binding.
    """
    identity, pcm, _ = read_pcm(path, include_file_sha256=include_file_sha256)
    return identity, pcm_wav(identity, pcm)


def pcm_wav(identity: dict, pcm: bytes) -> bytes:
    """Serialize a verified PCM snapshot without rereading its source."""
    rate, channels = identity["sample_rate"], identity["channels"]
    mask = identity.get("channel_mask")
    tag = WAVE_FORMAT_IEEE_FLOAT if mask is None else WAVE_FORMAT_EXTENSIBLE
    fmt = struct.pack("<HHIIHH", tag, channels, rate, rate * channels * 4, channels * 4, 32)
    fact = b""
    if mask is not None:
        fmt += struct.pack("<HHIH", 22, 32, mask, WAVE_FORMAT_IEEE_FLOAT) + SUBFORMAT_TAIL
        fact = struct.pack("<4sII", b"fact", 4, identity["frames"])
    header = struct.pack("<4sI4s4sI", b"RIFF", 20 + len(fmt) + len(fact) + len(pcm),
                         b"WAVE", b"fmt ", len(fmt))
    return header + fmt + fact + struct.pack("<4sI", b"data", len(pcm)) + pcm


def _pcm16_to_float32(data: bytes) -> bytes:
    # Batch conversions keep the explicit little-endian wire format and bound
    # temporary Python objects independently of the size of the clip.
    output = io.BytesIO()
    scale = (1 / 32768).__mul__
    block_bytes = 128 * 1024
    for offset in range(0, len(data), block_bytes):
        count = min(block_bytes, len(data) - offset) // 2
        words = struct.unpack_from(f"<{count}h", data, offset)
        output.write(struct.pack(f"<{count}f", *map(scale, words)))
    return output.getvalue()


def read_pcm(path: Path, *, require_pcm16: bool = False,
             include_file_sha256: bool = False) -> tuple[dict, bytes, int | None]:
    """Return identity, canonical float32 PCM, and any assigned speaker layout."""
    path = path.resolve()
    raw = read_stable_bytes(path, limit=100 * 1024 * 1024)
    return _decode_pcm(path, raw, require_pcm16=require_pcm16, include_file_sha256=include_file_sha256)


def _read_audio_identity(path: Path, previous: tuple[str, dict] | None) -> tuple[str, dict]:
    path = path.resolve()
    raw = read_stable_bytes(path, limit=100 * 1024 * 1024)
    byte_digest = hashlib.sha256(raw).hexdigest()
    if previous and previous[0] == byte_digest and previous[1]["path"] == str(path):
        return previous
    identity, _, _ = _decode_pcm(path, raw)
    return byte_digest, identity


def _wave_parts(raw: bytes, *, strict=False, require_pcm16=False, chunks=None):
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError("Supported: RIFF-WAV (PCM or float)")
    if len(raw) < 12 or struct.unpack_from("<I", raw, 4)[0] + 8 != len(raw):
        raise ValueError("Invalid RIFF length")
    fmt = data = None
    at = 12
    while at + 8 <= len(raw):
        name, length = struct.unpack_from("<4sI", raw, at)
        if chunks is not None:
            if len(chunks) >= 4096:
                raise ValueError("Too many WAV chunks")
            chunks.append((name, at + 8, length))
        chunk = raw[at + 8:at + 8 + length]
        if len(chunk) != length:
            raise ValueError("Incomplete WAV chunk")
        if name == b"fmt ":
            if fmt is not None:
                raise ValueError("Ambiguous WAV format chunks")
            fmt = chunk
        elif name == b"data":
            if data is not None:
                raise ValueError("Ambiguous WAV data chunks")
            data = chunk
        at += 8 + length + (length % 2)
    if strict and at != len(raw):
        raise ValueError("WAV chunk alignment mismatch")
    if fmt is None or data is None or len(fmt) < 16:
        raise ValueError("WAV requires fmt and data chunks")
    tag, channels, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", fmt)
    channel_mask = None
    if tag == WAVE_FORMAT_EXTENSIBLE:
        if (len(fmt) < 40 or struct.unpack_from("<H", fmt, 16)[0] < 22 or
                fmt[26:40] != SUBFORMAT_TAIL):
            raise ValueError("Invalid extensible WAV format")
        if strict and (struct.unpack_from("<H", fmt, 18)[0] != bits or
                       18 + struct.unpack_from("<H", fmt, 16)[0] != len(fmt)):
            raise ValueError("Unsupported extensible WAV precision or length")
        tag = struct.unpack_from("<H", fmt, 24)[0]
        channel_mask = struct.unpack_from("<I", fmt, 20)[0]
    elif strict and (len(fmt) == 17 or (len(fmt) >= 18 and
                                      18 + struct.unpack_from("<H", fmt, 16)[0] != len(fmt))):
        raise ValueError("Invalid WAV format length")
    if require_pcm16 and (tag != 1 or bits != 16):
        raise ValueError("Expected 16-bit integer PCM WAV")
    width = bits // 8
    if (not channels or not rate or not width or not align or align != channels * width or len(data) % align or
            byte_rate != rate * align or channels * 4 > 65535 or rate * channels * 4 > 0xffffffff):
        raise ValueError("Invalid WAV sample grid")
    return tag, channels, rate, bits, channel_mask, data


def overlay_grid(raw: bytes) -> tuple[int, int, int, int, int]:
    """Strict, unambiguous layout for an existing raw voice asset or replacement."""
    tag, channels, rate, bits, mask, data = _wave_parts(raw, strict=True)
    if not data or not ((tag == 1 and bits in (8,16,24,32)) or
                        (tag == WAVE_FORMAT_IEEE_FLOAT and bits in (32,64))):
        raise ValueError("Unsupported WAV encoding")
    if tag == WAVE_FORMAT_IEEE_FLOAT:
        fmt = "<f" if bits == 32 else "<d"
        if any(not math.isfinite(v[0]) for v in struct.iter_unpack(fmt, data)):
            raise ValueError("Nonfinite WAV samples")
    default = {1:4,2:3}.get(channels,0)
    if (channels > 2 and not mask) or (mask and mask.bit_count()!=channels):
        raise ValueError("WAV speaker mask does not match channels")
    return tag, bits, rate, channels, mask or default


def _decode_pcm(path: Path, raw: bytes, *, require_pcm16: bool = False,
                include_file_sha256: bool = False) -> tuple[dict, bytes, int | None]:
    tag, channels, rate, bits, channel_mask, data = _wave_parts(raw, require_pcm16=require_pcm16)
    if tag == WAVE_FORMAT_IEEE_FLOAT and bits == 32:
        pcm = data
    elif tag == 1 and bits == 16:
        pcm = _pcm16_to_float32(data)
    else:
        samples = array.array("f")
        if tag == 1 and bits in (8, 24, 32):
            scale = 1.0 / (1 << (bits - 1))
            if bits == 8:
                samples.extend((value - 128) * scale for value in data)
            elif bits == 24:
                samples.extend(int.from_bytes(data[i:i + 3], "little", signed=True) * scale
                               for i in range(0, len(data), 3))
            else:
                samples.extend(value * scale for value, in struct.iter_unpack("<i", data))
        elif tag == WAVE_FORMAT_IEEE_FLOAT and bits == 64:
            try:
                samples.extend(v[0] for v in struct.iter_unpack("<d", data))
            except OverflowError as exc:
                raise ValueError("Audio exceeds the float32 range") from exc
        else:
            raise ValueError("Unsupported WAV format")
        if sys.byteorder != "little":
            samples.byteswap()
        pcm = samples.tobytes()
    # Linear integer PCM normalization cannot produce a nonfinite sample.
    if not pcm or (tag == WAVE_FORMAT_IEEE_FLOAT and
                   any(not math.isfinite(v[0]) for v in struct.iter_unpack("<f", pcm))):
        raise ValueError("Empty or nonfinite audio data")
    frames = len(pcm) // (channels * 4)
    digest = hashlib.sha256(struct.pack("<II", rate, channels))
    digest.update(pcm)
    identity = {"path": str(path), "sha256": digest.hexdigest(),
                "algorithm": "rate-channels-float32le-v1", "sample_rate": rate, "channels": channels,
                "frames": frames, "duration_s": frames / rate}
    if channel_mask is not None:
        identity["channel_mask"] = channel_mask
    if include_file_sha256:
        identity["file_sha256"] = hashlib.sha256(raw).hexdigest()
    return identity, pcm, channel_mask or None
