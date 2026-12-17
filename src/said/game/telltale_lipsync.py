"""Portable voice envelope and narrowly scoped Culture Shock ANM retiming.

The original episode's VoiceData packets span 640 frames at 32 kHz. This
defines a useful 20 ms *audio* grid, not a purported animation frame clock.
LanguageResource has separate animation/voice handles. No native handle,
phoneme, character pose or game compatibility is inferred from the envelope.
The separate ANM API only changes timing of an already matched performance.
"""

import hashlib
import re
from math import isfinite
from pathlib import Path
from struct import Struct, pack_into

from said.dialogue.take_activity import _measure
from said.review.audio import _decode_pcm, overlay_grid

SCHEMA = "said.telltale.voice-curve.v1"
_FPS = 50
_MAX_SECONDS = 120
_MAX_WINDOWS = _MAX_SECONDS * _FPS


def _grid(frames, rate):
    if (
        type(rate) is not int
        or not 8000 <= rate <= 192000
        or type(frames) is not int
        or not 0 < frames <= _MAX_SECONDS * rate
    ):
        raise ValueError("invalid_voice_grid")


def _intervals(frames, rate):
    # Compute each boundary from zero so fractional samples never accumulate.
    start = 0
    for i in range(1, _MAX_WINDOWS + 1):
        end = min(frames, (i * rate + _FPS // 2) // _FPS)
        yield start, end
        if end == frames:
            break
        start = end


def _level(window, count, layout, rate):
    # Measure channels independently. Summing samples first can cancel speech.
    measurement = _measure(window, 0, count, layout, rate, False)
    return max(
        (
            c["ac_rms_dbfs"]
            for c in measurement["channels"]
            if not c["impulse_like"] and c["ac_rms_dbfs"] is not None
        ),
        default=-160.0,
    )


def _openings(levels):
    # The upper decile is less sensitive to a single loud burst than the peak.
    audible = sorted(db for db in levels if db > -60)
    if not audible:
        return [0.0] * len(levels)
    top = audible[9 * len(audible) // 10]
    floor = max(-60.0, top - 36.0)
    span = max(12.0, top - floor)
    raw = [min(1.0, max(0.0, (db - floor) / span)) ** 1.5 for db in levels]
    # Smooth within activity only. Keep pauses closed and never shift a boundary.
    padded = [0.0, *raw, 0.0]
    return [
        round((padded[i] + 2 * x + padded[i + 2]) / 4, 4) if x else 0.0
        for i, x in enumerate(raw)
    ]


def _result(windows, **fields):
    active = sum(row["end"] - row["start"] for row in windows if row["open"] > 0)
    return dict(
        schema=SCHEMA,
        native=False,
        method="ac_rms_20ms",
        review_required=True,
        status="activity" if active else "no_activity",
        active_frames=active,
        windows=windows,
        **fields,
    )


def voice_curve(wav: bytes) -> dict:
    """Produce half-open, contiguous sample windows. Never read a caller path.

    The opening is a normalized relative energy estimate, not a speech detector.
    Supply the exact final voice, after timing edits, without effects or music.
    """
    if type(wav) is not bytes or not 44 <= len(wav) <= 16 << 20:
        raise ValueError("invalid_voice_size")
    _, _, rate, channels, _ = overlay_grid(wav)
    if channels not in (1, 2):
        raise ValueError("isolated_voice_required")
    identity, pcm, _ = _decode_pcm(Path(), wav, include_file_sha256=True)
    frames = identity["frames"]
    _grid(frames, rate)
    layout = Struct("<" + "f" * channels)
    data = memoryview(pcm)
    bounds = list(_intervals(frames, rate))
    levels = [
        _level(data[a * layout.size : b * layout.size], b - a, layout, rate)
        for a, b in bounds
    ]
    rows = [
        {"start": a, "end": b, "open": v}
        for (a, b), v in zip(bounds, _openings(levels), strict=True)
    ]
    return _result(
        rows,
        sample_rate=rate,
        frames=frames,
        channels=channels,
        wav_sha256=identity["file_sha256"],
        pcm_sha256=identity["sha256"],
    )


def retime_curve(curve: dict, *, target_frames: int, target_rate: int) -> dict:
    """Project a measured envelope onto a known uniform change in playback speed.

    Never guess how a translation changes phonemes or pauses. After non-uniform
    editing, measure the finished voice again. Hashes refer to the source WAV.
    """
    _grid(target_frames, target_rate)
    if (
        type(curve) is not dict
        or curve.get("schema") != SCHEMA
        or curve.get("native") is not False
        or curve.get("method") != "ac_rms_20ms"
        or "source_frames" in curve
        or type(curve.get("channels")) is not int
        or curve["channels"] not in (1, 2)
        or type(curve.get("windows")) is not list
        or not 1 <= len(curve["windows"]) <= _MAX_WINDOWS
    ):
        raise ValueError("invalid_voice_curve")
    frames, rate = curve.get("frames"), curve.get("sample_rate")
    _grid(frames, rate)
    for key in ("wav_sha256", "pcm_sha256"):
        if type(curve.get(key)) is not str or not re.fullmatch(
            "[0-9a-f]{64}", curve[key]
        ):
            raise ValueError("invalid_voice_binding")
    rows = []
    start = 0
    for row, (a, b) in zip(curve["windows"], _intervals(frames, rate), strict=True):
        if (
            type(row) is not dict
            or type(row.get("start")) is not int
            or type(row.get("end")) is not int
            or (row["start"], row["end"]) != (a, b)
            or type(row.get("open")) not in (int, float)
            or not 0 <= row["open"] <= 1
            or not isfinite(row["open"])
        ):
            raise ValueError("invalid_voice_window")
        end = (b * target_frames + frames // 2) // frames
        if end <= start:
            raise ValueError("voice_window_collapsed")
        rows.append({"start": start, "end": end, "open": row["open"]})
        start = end
    return _result(
        rows,
        sample_rate=target_rate,
        frames=target_frames,
        channels=curve["channels"],
        source_frames=frames,
        source_rate=rate,
        wav_sha256=curve["wav_sha256"],
        pcm_sha256=curve["pcm_sha256"],
    )


# SamMax101 PC, legacy Animation and Flags serialization signatures. This is
# NOT the MTRE CompressedPhonemeKeys format used by later Telltale releases.
# The envelope transform belongs to telltale_audio.mbin_payload. The two track
# families below were checked against both original language pack inventories.
_SIGNATURE = (
    b"\x02\0\0\0\x0f\0\0\0class Animation\x54\x31\xdd\x50"
    b"\x0b\0\0\0class Flags\xf9\xb6\x9c\x7b\0\0\0\0"
)
_GROUPS = (
    (b"class CompressedQuaternionKeys", 0),
    (b"class CompressedVector3Keys", 512),
)
_BONE = re.compile(
    rb"[A-Za-z0-9]+_(?:jaw|(?:teeth(?:Upper|Lower)|nose|tongue|glasses)_LS|"
    rb"(?:cheek|mouth(?:Corner|(?:Lower|Upper)(?:Inner|Outer)?)(?:Row2)?)_[LR]_LS)"
)
_KEY = Struct("<HI")
_ANIMATION_LIMIT = 2 << 20


def animation_index(entries) -> dict[str, dict]:
    """Return unique numeric candidates from a single validated archive_index.

    Never combine languages by stem. Resolve each handle in the selected pack
    with read_entry and verify its embedded name before considering an overlay.
    """
    selected, duplicates = {}, set()
    for row in entries:
        name = row.get("name") if isinstance(row, dict) else None
        if not isinstance(name, str) or not re.fullmatch(
            r"[0-9]{8}\.anm", name, re.ASCII | re.IGNORECASE
        ):
            continue
        key = name[:8]
        if key in selected:
            duplicates.add(key)
        selected[key] = row
    return {key: row for key, row in selected.items() if key not in duplicates}


def _require(ok):
    if not ok:
        raise ValueError("invalid_telltale_animation")


def _animation(data, voice_id):
    from .telltale_audio import mbin_payload

    _require(type(voice_id) is str and re.fullmatch(r"[0-9]{8}", voice_id))
    _require(type(data) is bytes and 128 <= len(data) <= _ANIMATION_LIMIT)
    raw = mbin_payload(data)
    pos = 4

    def take(n):
        nonlocal pos
        _require(n <= len(raw) - pos)
        pos += n
        return raw[pos - n : pos]

    def fields(fmt):
        layout = Struct("<" + fmt)
        return layout.unpack(take(layout.size))

    def string():
        (size,) = fields("I")
        _require(0 < size <= 96)
        return take(size)

    _require(take(len(_SIGNATURE)) == _SIGNATURE)
    (block,) = fields("I")
    name = string()
    _require(block == 8 + len(name) and name == (voice_id + ".anm").encode("ascii"))
    timing = [pos]
    duration, size, channels, groups = fields("fIII")
    _require(0 < duration <= _MAX_SECONDS and size == len(raw) - timing[0] - 4)
    _require(groups == 2 and channels in (18, 22, 24, 32, 52))
    bones = []
    keyframes = 0
    common = True
    for group, (kind, flags) in enumerate(_GROUPS):
        _require(string() == kind)
        (count,) = fields("I")
        _require(count * 2 == channels)
        for i in range(count):
            bone = string()
            _require(_BONE.fullmatch(bone))
            if group == 0:
                _require(bone not in bones)
                bones.append(bone)
            else:
                _require(bones[i] == bone)
            (flag,) = fields("I")
            _require(flag == flags)
            if group == 1:
                _require(all(isfinite(v) for v in fields("6f")))
            end_at = pos + 4
            start, end, n = fields("ffH")
            _require(start == 0 and 0 <= end <= duration and n <= 16384)
            _require(n >= 2 if end else n == 1 - group)
            if end:
                timing.append(end_at)
                common &= end == duration
            # Each key holds a tagged 14-bit relative time and a packed pose.
            # Verify endpoints and ordering without decoding or altering poses.
            previous = -1
            for j, (word, _) in enumerate(_KEY.iter_unpack(take(n * _KEY.size))):
                tag, tick = divmod(word, 16384)
                if j == 0:
                    first_tag = tag
                    _require(tick == 0 and tag in (1, 2))
                _require(tag == first_tag and tick > previous)
                previous = tick
            if end:
                _require(previous == 16383)
                common &= first_tag == 2
            keyframes += n
    _require(pos == len(raw))
    _require(
        any(b.endswith(b"_jaw") for b in bones) and any(b"_mouth" in b for b in bones)
    )
    layout = hashlib.sha256(_SIGNATURE + b"\0".join(bones)).hexdigest()
    info = {
        "format": "sammax101_anm",
        "version": "50dd3154",
        "voice_id": voice_id,
        "duration": duration,
        "channels": channels,
        "bones": [b.decode("ascii") for b in bones],
        "layout_sha256": layout,
        "keyframes": keyframes,
        "active_channels": len(timing) - 1,
        "sha256": hashlib.sha256(data).hexdigest(),
        "retime_supported": common and len(timing) > 1,
        "review_required": True,
    }
    return info, raw, timing


def inspect_animation(data: bytes, *, voice_id: str) -> dict:
    """Validate an original numeric PC lip animation. No localization is implied."""
    return _animation(data, voice_id)[0]


def retime_animation(
    data: bytes,
    *,
    voice_id: str,
    source_frames: int,
    source_rate: int,
    target_frames: int,
    target_rate: int,
) -> bytes:
    """Scale a matching native performance by the exact *voice* duration ratio.

    Pass unpadded frame counts of the same recording before and after a uniform
    speed change. Preserve authored pauses and the animation's original offset
    from the audio end proportionally. Never transfer poses between speakers.
    """
    from .telltale_audio import mbin_payload

    _grid(source_frames, source_rate)
    _grid(target_frames, target_rate)
    info, raw, timing = _animation(data, voice_id)
    if not info["retime_supported"]:
        raise ValueError("unsupported_animation_timing")
    ratio = (target_frames * source_rate) / (source_frames * target_rate)
    adjusted = info["duration"] * ratio
    _require(0 < adjusted <= _MAX_SECONDS)
    result = bytearray(raw)
    for offset in timing:
        pack_into("<f", result, offset, adjusted)
    encoded = mbin_payload(bytes(result), encrypt=True)
    check, plain, positions = _animation(encoded, voice_id)
    _require(positions == timing and plain == result and check["retime_supported"])
    _require(ratio != 1 or encoded == data)
    return encoded
