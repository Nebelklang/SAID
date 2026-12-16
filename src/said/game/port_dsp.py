"""Standalone big-endian Nintendo DSP ADPCM, mono, without loops."""
import struct


_HEADER = 0x60
_PREFIX = struct.Struct(">IIIHHIII")
_STATE = struct.Struct(">16hHHhh")


def inspect_dsp(data: bytes) -> dict:
    """Return PCM frame count (samples for mono), sample rate and channels."""
    if type(data) is not bytes or len(data) < _HEADER:
        raise ValueError("Missing DSP header")
    frames, nibbles, rate, loop, codec, start, end, current = _PREFIX.unpack_from(data)
    if loop or codec or current not in (0, 2) or not frames or not 1 <= rate <= 192000:
        raise ValueError("Expected unlooped mono DSP ADPCM")
    blocks = (frames + 13) // 14
    if nibbles != frames + blocks * 2 or start >= nibbles or end >= nibbles:
        raise ValueError("DSP nibble count mismatch")
    used = _HEADER + (nibbles + 1) // 2
    full = _HEADER + blocks * 8
    if len(data) not in (used, full, (full + 31) & ~31) or any(data[full:]):
        raise ValueError("DSP payload size or alignment mismatch")
    gain, initial = struct.unpack_from(">HH", data, 0x3c)
    if gain or initial != data[_HEADER] or any(data[0x44:_HEADER]):
        raise ValueError("Unsupported DSP header state")
    for pos in range(_HEADER, used, 8):
        if data[pos] >= 0x80:
            raise ValueError("Invalid DSP predictor index")
    return {"rate": rate, "channels": 1, "frames": frames}


def _clip(n):
    return -32768 if n < -32768 else 32767 if n > 32767 else n


def _predict(c1, c2, h1, h2):
    return (c1 * h1 + c2 * h2 + 1024) >> 11


def decode_dsp(data: bytes) -> bytes:
    """Decode the declared samples only, in signed PCM16 little-endian order."""
    frames = inspect_dsp(data)["frames"]
    state = _STATE.unpack_from(data, 0x1c)
    h1, h2 = state[-2:]
    pcm = bytearray(frames * 2)
    for first in range(0, frames, 14):
        pos = _HEADER + first // 14 * 8
        predictor, shift = divmod(data[pos], 16)
        c1, c2 = state[2 * predictor:2 * predictor + 2]
        for j in range(min(14, frames - first)):
            pair = data[pos + 1 + j // 2]
            code = pair & 15 if j & 1 else pair >> 4
            delta = (code if code < 8 else code - 16) << shift
            h1, h2 = _clip(_predict(c1, c2, h1, h2) + delta), h1
            struct.pack_into("<h", pcm, (first + j) * 2, h1)
    return bytes(pcm)


def _encode_block(samples, predictors, h1, h2):
    # Estimate scale from the original waveform, then score neighbouring
    # scales using reconstructed history, the same history the decoder sees.
    best = None
    for (c1, c2), index in predictors.items():
        a, b = h1, h2
        peak = 0
        for sample in samples:
            peak = max(peak, abs(sample - _predict(c1, c2, a, b)))
            a, b = sample, a
        scale = max(0, min(15, peak.bit_length() - 3))
        for shift in range(max(0, scale - 1), min(15, scale + 1) + 1):
            a, b = h1, h2
            error = 0
            codes = []
            half = (1 << shift) // 2
            for sample in samples:
                estimate = _predict(c1, c2, a, b)
                code = (sample - estimate + half) >> shift
                code = -8 if code < -8 else 7 if code > 7 else code
                a, b = _clip(estimate + (code << shift)), a
                error += (sample - a) ** 2
                if best is not None and error >= best[0]:
                    break
                codes.append(code & 15)
            else:
                best = (error, (index << 4) | shift, codes, a, b)
                if not error:
                    return best
    return best


def encode_dsp(template: bytes, pcm: bytes) -> bytes:
    """Use template predictors and initial histories. Preserve unused padding."""
    frames = inspect_dsp(template)["frames"]
    if type(pcm) is not bytes or len(pcm) != frames * 2:
        raise ValueError("Expected exactly one PCM16LE sample per mono frame")
    state = _STATE.unpack_from(template, 0x1c)
    h1, h2 = state[-2:]
    predictors = {}
    for i in range(8):
        predictors.setdefault(state[2 * i:2 * i + 2], i)
    out = bytearray(template)
    for first in range(0, frames, 14):
        count = min(14, frames - first)
        samples = struct.unpack_from(f"<{count}h", pcm, first * 2)
        _, header, codes, h1, h2 = _encode_block(samples, predictors, h1, h2)
        pos = _HEADER + first // 14 * 8
        out[pos] = header
        for j in range(0, count, 2):
            dest = pos + 1 + j // 2
            low = codes[j + 1] if j + 1 < count else out[dest] & 15
            out[dest] = (codes[j] << 4) | low
    struct.pack_into(">H", out, 0x3e, out[_HEADER])
    return bytes(out)
