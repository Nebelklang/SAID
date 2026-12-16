"""Blind short texture ID and lossless H.264 in-stream receipts.

An ID is a lookup hint, never a signature. The full export record has its own
digest. Deliberately do not search multiple alignments on a failed read.
"""
from hashlib import sha256
from pathlib import Path
import base64
import subprocess

from .render_mark import verify_record

_UUID = "78f10a683e4b46f393563c8d02dc8fa7"
_PREFIX = b"SAIDV1."
_LIMIT = 16777216


def _code(key):
    return key + sha256(b"said.texture.dc1" + key).digest()[:4]


def _grid(rgb, alpha, offset):
    """Fixed 8x8 lattice. Smooth areas and partially covered blocks carry no bits."""
    import numpy as np

    h, w = alpha.shape
    blocks = rgb.reshape(h//8, 8, w//8, 8, 3)
    y = (blocks[..., 0]*77 + blocks[..., 1]*150 + blocks[..., 2]*29) / 256
    mean = y.mean(axis=(1, 3))
    spread = y.std(axis=(1, 3))
    active = (alpha.reshape(h//8, 8, w//8, 8).all(axis=(1, 3)) &
              (spread >= 5) & (mean >= 8) & (mean <= 247))
    top, left = np.indices(mean.shape, dtype=np.int64)
    top += offset//8
    index = (top % 8)*8 + left % 8
    # Position-dependent polarity suppresses bias from a repeated source pattern.
    mix = (top*65537 + left + 12345) & 0xffffffff
    for _ in range(2):
        mix = ((mix ^ (mix >> 16))*0x45d9f3b) & 0xffffffff
    return mean, active, index, (mix >> 16) & 1


def _process(image, mask=None, key=None):
    import numpy as np
    from PIL import Image

    w, h = image.size
    if w*h > _LIMIT or w < 128 or h < 128:
        return None
    w, h = w//8*8, h//8*8
    if key is not None:
        symbols = np.unpackbits(np.frombuffer(_code(key), dtype=np.uint8))
    votes = np.zeros(64)
    count = np.zeros(64)
    for start in range(0, h, 128):
        box = (0, start, w, min(h, start+128))
        pixels = np.array(image.crop(box).convert("RGBA"))
        alpha = pixels[..., 3] == 255
        if mask is not None:
            alpha &= (np.asarray(mask.crop(box)) > 0 if isinstance(mask, Image.Image)
                      else mask[start:box[3], :w])
        rgb = pixels[..., :3].astype(np.int32)
        mean, active, index, flip = _grid(rgb, alpha, start)
        if key is not None:
            # Luma DC is the block mean. Interleaved quantizers at 4k and 4k+2.
            # A common offset preserves local contrast and hue except at saturation.
            goal = (symbols[index] ^ flip)*2
            shift = np.rint((goal - mean + 2) % 4 - 2).astype(np.int32)
            shift[~active] = 0
            rgb += shift.repeat(8, axis=0).repeat(8, axis=1)[..., None]
            pixels[..., :3] = rgb.clip(0, 255)
            image.paste(Image.fromarray(pixels).convert(image.mode), box)
        else:
            score = np.cos(mean * (np.pi/2)) * (1-2*flip)
            votes += np.bincount(index[active], weights=score[active], minlength=64)
            count += np.bincount(index[active], minlength=64)
    if key is not None or count.min() < 2:
        return None
    result = np.packbits(votes < 0).tobytes()
    if _code(result[:4]) != result:
        return None
    return result[:4].hex()


def embed_texture(image, mask, key):
    """Return a separate image only if its ID is actually readable without a mask."""
    if min(image.size) < 128:
        return None
    out = image.copy()
    _process(out, mask, key)
    if _process(out) == key.hex() and _process(image) != key.hex():
        return out
    return None


def read_texture(path):
    from PIL import Image
    with Image.open(path, formats=("PNG", "JPEG", "DDS", "WEBP")) as img:
        if img.width * img.height > _LIMIT or getattr(img, "is_animated", False):
            raise ValueError("unsupported_image")
        key = _process(img)
        if key is None:
            raise ValueError("no_visual_id")
        return {"texture_id": key, "signal": "dc1", "verified_content": False}


def video_args(mark):
    """Attach the compact receipt to the encoder output, independent of MP4 tags."""
    token = bytes.fromhex(mark["SAID_TOKEN"])
    packed = base64.b64decode(mark["SAID_RECORD"], validate=True)
    verify_record(token, packed)
    value = (_PREFIX + base64.urlsafe_b64encode(token + packed).rstrip(b"=")).decode("ascii")
    return ["-bsf:v", f"h264_metadata=sei_user_data={_UUID}+{value}"]


def read_video(path, ffmpeg="ffmpeg"):
    """Read the leading H.264 access unit directly. Only inspect a local movie or elementary stream."""
    path = Path(path).resolve(strict=True)
    with path.open("rb") as stream:
        head = stream.read(12)
    if head[4:8] == b"ftyp":
        fmt = "mov"
    elif head.startswith(b"\x1aE\xdf\xa3"):
        fmt = "matroska"
    elif head.startswith((b"\0\0\1", b"\0\0\0\1")):
        fmt = "h264"
    else:
        raise ValueError("unsupported_video")
    data = subprocess.run(
        [str(ffmpeg), "-nostdin", "-v", "error", "-protocol_whitelist", "file",
         "-f", fmt, "-i", str(path), "-map", "0:v:0", "-frames:v", "1",
         "-c:v", "copy", "-bsf:v", "h264_mp4toannexb,filter_units=pass_types=6",
         "-f", "h264", "pipe:1"], timeout=30, capture_output=True, check=True).stdout
    intro = bytes.fromhex(_UUID) + _PREFIX
    if data.count(intro) != 1:
        raise ValueError("missing_or_ambiguous_video_record")
    payload, end, _ = data.split(intro, 1)[1].partition(b"\0")
    if not end or len(payload) > 22000:
        raise ValueError("invalid_video_record")
    blob = base64.b64decode(payload + b"="*(-len(payload) % 4), altchars=b"-_", validate=True)
    record = verify_record(blob[:12], blob[12:])
    if record["kind"] != "mp4":
        raise ValueError("invalid_video_record")
    return {**record, "signal": "h264_sei", "stream_rechecked": False}
