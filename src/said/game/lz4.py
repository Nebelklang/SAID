"""LZ4 block decoder (the plain block format, no frame header); standard library only."""


def decompress(data, expected_size, limit=None):
    """The decoded block. With `limit`, decoding stops once that many bytes exist and the prefix is returned."""
    if not isinstance(expected_size, int) or not 0 <= expected_size <= 16 * 1024 * 1024:
        raise ValueError("bad decompressed size")
    want = expected_size if limit is None else min(limit, expected_size)
    out = bytearray()
    at, end = 0, len(data)
    while at < end and len(out) < want:
        token = data[at]
        at += 1
        count = token >> 4
        if count == 15:
            while True:
                if at >= end:
                    raise ValueError("truncated LZ4 literal length")
                step = data[at]
                at += 1
                count += step
                if step != 255:
                    break
                if count > expected_size:
                    raise ValueError("LZ4 literal run too long")
        if at + count > end or len(out) + count > expected_size:
            raise ValueError("LZ4 literals run past the data")
        out += data[at:at + count]
        at += count
        if at >= end:
            break
        if at + 2 > end:
            raise ValueError("truncated LZ4 offset")
        offset = data[at] | (data[at + 1] << 8)
        at += 2
        if offset == 0 or offset > len(out):
            raise ValueError("bad LZ4 offset")
        length = token & 15
        if length == 15:
            while True:
                if at >= end:
                    raise ValueError("truncated LZ4 match length")
                step = data[at]
                at += 1
                length += step
                if step != 255:
                    break
                if length > expected_size:
                    raise ValueError("LZ4 match too long")
        length += 4
        if len(out) + length > expected_size:
            raise ValueError("LZ4 match runs past the declared size")
        start = len(out) - offset
        if offset >= length:
            out += out[start:start + length]
        else:
            out += (bytes(out[start:]) * (length // offset + 1))[:length]
    if limit is None and len(out) != expected_size:
        raise ValueError("decompressed size differs from the declared size")
    return bytes(out[:want])
