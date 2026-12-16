"""Classic standalone VAGp 0x20 mono speech, no loops or extensions.

The caller must know this is a single mono stream. The classic header alone
cannot identify every game-specific interleave. See psx-spx VAG and psx.wiki
SPU ADPCM. This module does not interpret archives or resample PCM.
"""

import struct


_FILTERS = ((0, 0), (60, 0), (115, -52), (98, -55), (122, -60))
_PCM = struct.Struct("<28h")
_HEADER = 48
_BLOCK = 16


def inspect_vag(data: bytes) -> dict:
    """Check all blocks. Count every declared block including leading silence."""
    if not isinstance(data, bytes) or len(data) < _HEADER + _BLOCK:
        raise ValueError("VAG: expected a complete VAGp byte stream")
    tag, version, interleave, size, rate = struct.unpack_from(">4s4I", data)
    if tag != b"VAGp" or version != 0x20:
        raise ValueError("VAG: only classic big-endian VAGp version 0x20 supported")
    if interleave or any(data[20:32]) or data[32:36].lower() == b"ster":
        raise ValueError("VAG: unsupported interleave, stereo or header extension")
    if size != len(data) - _HEADER or size % _BLOCK:
        raise ValueError("VAG: expected exactly the declared whole blocks")
    if not 8000 <= rate <= 48000:
        raise ValueError("VAG: unsupported sample rate")
    for pos in range(_HEADER, len(data), _BLOCK):
        control, flags = data[pos], data[pos + 1]
        if control >> 4 >= len(_FILTERS) or (control & 15) > 12:
            raise ValueError("VAG: invalid SPU predictor or shift")
        expected = 1 if pos + _BLOCK == len(data) else 0
        if flags != expected:
            raise ValueError("VAG: expected an unlooped stream with one final stop flag")
    return dict(rate=rate, channels=1, frames=size // _BLOCK * 28)


def _predict(weights, last, prev):
    return (weights[0] * last + weights[1] * prev + 32) >> 6


def _clip(n):
    return -32768 if n < -32768 else 32767 if n > 32767 else n


def decode_vag(data: bytes) -> bytes:
    """Return mono signed PCM16LE at the stream's sample rate."""
    info = inspect_vag(data)
    result = bytearray(info["frames"] * 2)
    last = prev = 0
    for block, pos in enumerate(range(_HEADER, len(data), _BLOCK)):
        control = data[pos]
        weights = _FILTERS[control >> 4]
        step = 1 << (12 - (control & 15))
        samples = []
        for pair in data[pos + 2:pos + _BLOCK]:
            for code in (pair & 15, pair >> 4):
                signed = code if code < 8 else code - 16
                last, prev = _clip(_predict(weights, last, prev) + signed * step), last
                samples.append(last)
        _PCM.pack_into(result, block * _PCM.size, *samples)
    return bytes(result)


def _estimate(weights, samples, last, prev):
    # Smallest power of two covering the open-loop prediction errors.
    step = 1
    for value in samples:
        error = value - _predict(weights, last, prev)
        step = max(step, (error + 6) // 7, (7 - error) // 8)
        last, prev = value, last
    return min(12, (step - 1).bit_length())


def _compress(samples, history):
    # Compare actual reconstructed errors including quantized feedback. Test
    # a finer step for isolated peaks and a coarser one for feedback overshoot.
    best = None
    for predictor, weights in enumerate(_FILTERS):
        power = _estimate(weights, samples, *history)
        for bits in (power, power - 1, power + 1):
            if not 0 <= bits <= 12:
                continue
            step = 1 << bits
            last, prev = history
            payload = bytearray(14)
            loss = 0
            for i, value in enumerate(samples):
                predicted = _predict(weights, last, prev)
                code = (value - predicted + step // 2) >> bits
                code = max(-8, min(7, code))
                last, prev = _clip(predicted + code * step), last
                loss += (value - last) ** 2
                if best is not None and loss >= best:
                    break
                payload[i // 2] |= (code & 15) << (4 * (i % 2))
            else:
                best = loss
                choice = (predictor << 4 | (12 - bits), payload, (last, prev))
                if not loss:
                    return choice
    return choice


def encode_vag(template: bytes, pcm: bytes) -> bytes:
    """Replace only the control and residuals. Preserve header and flag bytes."""
    info = inspect_vag(template)
    if not isinstance(pcm, bytes) or len(pcm) != 2 * info["frames"]:
        raise ValueError("VAG: expected matching mono PCM16LE bytes")
    result = bytearray(template)
    history = (0, 0)
    for block, samples in enumerate(_PCM.iter_unpack(pcm)):
        pos = _HEADER + block * _BLOCK
        control, payload, history = _compress(samples, history)
        result[pos] = control
        result[pos + 2:pos + _BLOCK] = payload
    return bytes(result)
