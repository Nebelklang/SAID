"""SAID PNG v1. A private ancillary record and optionally 96 blue low bits.

The chunk is unsafe to copy to a different image. Pixel-exact exports use
the record alone. No raster dependency is needed for those files.
"""
from hashlib import sha256
from io import BytesIO
from struct import Struct, pack, unpack_from
from zlib import crc32

from .render_mark import MAX_PACKED, make_record, verify_record


_PNG = b"\x89PNG\r\n\x1a\n"
_TYPE = b"saID"
_POINTS = Struct(">96I")
_MODES = ("metadata_only", "too_short", "embedded")
_KNOWN = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"gAMA", b"cHRM", b"sRGB",
          b"iCCP", b"sBIT", b"bKGD", b"pHYs", b"eXIf"}


def _chunks(data):
    """Validate boundaries and CRCs before splicing. Never scan compressed bytes for tags."""
    if not data.startswith(_PNG):
        raise ValueError("Invalid PNG signature")
    offset, pixels, ended = 8, False, False
    view = memoryview(data)
    while offset + 12 <= len(data):
        size, tag = unpack_from(">I4s", data, offset)
        end = offset + 12 + size
        if (end > len(data) or size > 0x7fffffff or
                crc32(view[offset + 4:end - 4]) != unpack_from(">I", data, end - 4)[0]):
            raise ValueError("Invalid PNG chunk")
        if offset == 8 and (tag != b"IHDR" or size != 13):
            raise ValueError("Invalid PNG header")
        if (tag == b"IHDR" and offset != 8 or not tag.isalpha() or
                tag[:1].isupper() and tag not in _KNOWN):
            raise ValueError("Invalid PNG chunk type")
        if tag == b"IDAT":
            if ended:
                raise ValueError("Noncontiguous PNG image data")
            pixels = True
        elif pixels:
            ended = True
        if tag == b"IEND" and (size or not pixels or end != len(data)):
            raise ValueError("Invalid PNG end")
        yield tag, view[offset:end]
        if tag == b"IEND":
            return
        offset = end
    raise ValueError("Truncated PNG")


def _parse(data):
    parts, record = [], None
    for tag, chunk in _chunks(data):
        if tag == _TYPE:
            if record is not None or len(chunk) > 12 + 14 + _POINTS.size + MAX_PACKED:
                raise ValueError("Invalid PNG record")
            record = bytes(chunk[8:-4])
        else:
            parts.append((tag, chunk))
    return parts, record


def _raster(data, parts):
    # Keep palette, colour key, animation, high bit depth, interlacing and
    # unknown image-dependent ancillary data byte-exact.
    width, height, depth, colour, compression, filtering, interlace = unpack_from(">IIBBBBB", data, 16)
    if (depth != 8 or colour not in (2, 6) or compression or filtering or interlace or
            width * height > 16777216 or
            any(tag not in _KNOWN and tag[-1:].isupper() for tag, _ in parts)):
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    with Image.open(BytesIO(data), formats=["PNG"]) as image:
        image.load()
        return image.copy()


def _positions(image, mask):
    from PIL import Image, ImageChops

    alpha = image.getchannel("A") if image.mode == "RGBA" else Image.new("L", image.size, 255)
    if mask is not None:
        if not isinstance(mask, Image.Image):
            import numpy as np

            if not isinstance(mask, np.ndarray) or mask.dtype != np.bool_ or mask.shape != image.size[::-1]:
                raise ValueError("Expected a boolean PNG mask matching the image")
            mask = Image.fromarray(mask).convert("L")
        if mask.mode != "L" or mask.size != image.size:
            raise ValueError("Expected an L mask matching the image")
        alpha = ImageChops.multiply(alpha, mask.point(lambda v: 255 if v else 0))
    pixels = alpha.tobytes()
    step = pixels.count(b"\xff") // 96
    if not step:
        return ()
    result, start = [], 0
    for _ in range(96):
        index = pixels.index(b"\xff", start)
        result.append(index)
        start = index + step
    return tuple(result)


def _signal(image, points, token=None):
    """Extract and clear carrier bits, or set them without touching alpha."""
    value = 0
    for i, index in enumerate(points):
        x, y = index % image.width, index // image.width
        if y >= image.height:
            raise ValueError("Invalid PNG signal location")
        pixel = image.getpixel((x, y))
        if len(pixel) == 4 and pixel[3] != 255:
            raise ValueError("Invalid PNG signal alpha")
        value = (value << 1) | (pixel[2] & 1)
        bit = 0 if token is None else (token[i // 8] >> (7 - i % 8)) & 1
        image.putpixel((x, y), (*pixel[:2], (pixel[2] & 254) | bit, *pixel[3:]))
    return value.to_bytes(12, "big")


def _digest(parts, header, image=None):
    # Bind the mode, location map and all original metadata. With a signal,
    # hash decoded pixels with only the carriers cleared to avoid a hash cycle.
    digest = sha256(header + _PNG)
    for tag, chunk in parts:
        if image is None or tag != b"IDAT":
            digest.update(chunk)
    if image is not None:
        digest.update(image.tobytes())
    return digest.hexdigest()


def mark_png(data: bytes, settings: dict, mask=None, *, metadata_only=False) -> bytes:
    parts, old = _parse(data)
    if old is not None:
        raise ValueError("PNG already marked")
    image = None if metadata_only else _raster(data, parts)
    points = _positions(image, mask) if image is not None else ()
    if points and settings.get("workflow") == "texture":
        from .visual_mark import embed_texture
        key = make_record(settings, sha256(data).hexdigest(), "png")[0][:4]
        carrier = embed_texture(image, mask, key)
        if carrier is not None:
            # Keep the existing 96 carrier samples within one blue step.
            for pos in points:
                xy = pos % image.width, pos // image.width
                pixel = list(carrier.getpixel(xy))
                pixel[2] = image.getpixel(xy)[2]
                carrier.putpixel(xy, tuple(pixel))
            image = carrier
            settings = dict(settings, texture_id=key.hex(), texture_signal="dc1")
    return _marked_parts(data, parts, image, points, settings)


def _marked_parts(data, parts, image, points, settings):
    mode = 2 if points else 1 if image is not None else 0
    header = bytes((1, mode))
    if points:
        header += _POINTS.pack(*points)
        _signal(image, points)
    token, packed = make_record(settings, _digest(parts, header, image if points else None), "png")
    body = _TYPE + header + token + packed
    record = pack(">I", len(body) - 4) + body + pack(">I", crc32(body))
    if points:
        _signal(image, points, token)
        if settings.get("texture_signal") == "dc1":
            from .visual_mark import _process
            if _process(image) != settings["texture_id"]:
                # A marginal vote after low-bit packing must not block a valid export.
                basic = {k:v for k,v in settings.items() if k not in ("texture_id", "texture_signal")}
                return _marked_parts(data, parts, _raster(data, parts), points, basic)
        encoded = BytesIO()
        image.save(encoded, "PNG")
        payload = [chunk for tag, chunk in _chunks(encoded.getvalue()) if tag == b"IDAT"]
        first = next(i for i, (tag, _) in enumerate(parts) if tag == b"IDAT")
        last = first + sum(tag == b"IDAT" for tag, _ in parts)
        parts[first:last] = [(b"IDAT", chunk) for chunk in payload]
    return b"".join([_PNG, *(chunk for _, chunk in parts[:-1]), record, parts[-1][1]])


def read_png(data: bytes) -> dict:
    parts, record = _parse(data)
    if record is None:
        raise ValueError("unmarked")
    if len(record) < 15 or record[0] != 1 or record[1] >= len(_MODES):
        raise ValueError("Invalid PNG mark")
    mode = _MODES[record[1]]
    size = 2 + (_POINTS.size if mode == "embedded" else 0)
    if len(record) <= size + 12:
        raise ValueError("Truncated PNG mark")
    token = record[size:size + 12]
    result = verify_record(token, record[size + 12:])
    image = None
    if mode == "embedded":
        image = _raster(data, parts)
        points = _POINTS.unpack_from(record, 2)
        if (image is None or tuple(sorted(set(points))) != points or
                _signal(image, points) != token):
            raise ValueError("PNG signal mismatch")
    if result["kind"] != "png" or result["content_sha256"] != _digest(parts, record[:size], image):
        raise ValueError("PNG content mismatch")
    return {**result, "signal": mode}
