"""Synthetic, non-musical fixtures for the portable voice clock."""

import hashlib
import io
import json
import struct
import wave

import pytest

from said.game.telltale_audio import mbin_payload
from said.game.telltale_lipsync import (
    animation_index,
    inspect_animation,
    retime_animation,
    retime_curve,
    voice_curve,
)
from said.review.audio import pcm_wav


def _wav(values, rate=32000, channels=1):
    out = io.BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setparams((channels, 2, rate, 0, "NONE", ""))
        stream.writeframes(struct.pack(f"<{len(values)}h", *values))
    return out.getvalue()


def _speech():
    # Two synthetic bursts with different level and a 60 ms gap.
    return [0] * 640 + [-320, 320] * 640 + [0] * 1920 + [-5000, 5000] * 640 + [0] * 640


def test_original_voice_packet_clock_and_pins():
    raw = _wav(_speech())
    curve = voice_curve(raw)
    assert curve["schema"] == "said.telltale.voice-curve.v1"
    assert curve["native"] is False and curve["review_required"] is True
    assert curve["frames"] == 9 * 640 and curve["sample_rate"] == 32000
    assert curve["wav_sha256"] == hashlib.sha256(raw).hexdigest()
    floats = struct.pack("<5760f", *(x / 32768 for x in _speech()))
    assert (
        curve["pcm_sha256"]
        == hashlib.sha256(struct.pack("<II", 32000, 1) + floats).hexdigest()
    )
    assert "path" not in json.dumps(curve, allow_nan=False)
    other = voice_curve(pcm_wav(curve, floats))
    assert (
        other["pcm_sha256"] == curve["pcm_sha256"]
        and other["wav_sha256"] != curve["wav_sha256"]
    )
    assert other["windows"] == curve["windows"]
    assert curve["active_frames"] == 4 * 640 and curve["status"] == "activity"
    rows = curve["windows"]
    assert [(r["start"], r["end"]) for r in rows] == [
        (640 * i, 640 * i + 640) for i in range(9)
    ]
    assert [i for i, r in enumerate(rows) if r["open"]] == [1, 2, 6, 7]
    assert 0 < rows[1]["open"] < rows[6]["open"] <= 1


@pytest.mark.parametrize(
    "samples",
    [[0] * 640, [4000] * 1920, [0] * 350 + [32767] + [0] * 700, [-5, 5] * 640],
)
def test_dc_silence_click_and_low_noise_are_closed(samples):
    curve = voice_curve(_wav(samples))
    assert curve["active_frames"] == 0 and curve["status"] == "no_activity"
    assert all(r["open"] == 0 for r in curve["windows"])


def test_opposed_stereo_and_unaligned_end():
    values = _speech() + [91]
    stereo = [v for x in values for v in (x, -x)]
    curve = voice_curve(_wav(stereo, channels=2))
    assert curve["windows"] == voice_curve(_wav(values))["windows"]
    assert curve["windows"][-1] == {"start": 5760, "end": 5761, "open": 0.0}


def test_fractional_clock_and_uniform_retime():
    source = voice_curve(_wav(_speech(), 11025))
    rows = source["windows"]
    assert rows[-1]["end"] == 5760
    assert all(abs(r["start"] - 11025 * i / 50) <= 0.5 for i, r in enumerate(rows))
    target = retime_curve(source, target_frames=29157, target_rate=48000)
    assert target["source_frames"] == 5760 and target["source_rate"] == 11025
    assert target["pcm_sha256"] == source["pcm_sha256"]
    assert target["windows"][-1]["end"] == 29157
    for a, b in zip(rows, target["windows"], strict=True):
        assert (
            b["open"] == a["open"]
            and abs(b["start"] - a["start"] * 29157 / 5760) <= 0.5
        )
    with pytest.raises(ValueError):
        retime_curve(target, target_frames=29157, target_rate=48000)
    with pytest.raises(ValueError):
        retime_curve(source, target_frames=1, target_rate=48000)


@pytest.mark.parametrize(
    "change", [{"open": float("nan")}, {"open": 2}, {"start": True}, {"end": 639}]
)
def test_invalid_envelope_is_not_accepted(change):
    curve = voice_curve(_wav(_speech()))
    curve["windows"][0].update(change)
    with pytest.raises(ValueError):
        retime_curve(curve, target_frames=5760, target_rate=32000)


@pytest.mark.parametrize(
    "bad",
    [
        b"NIBM",
        _wav([0] * 32, 7999),
        _wav([2] * 123, channels=3),
        _wav(_speech())[:-1],
        _wav([0] * (8000 * 120 + 1), 8000),
        pcm_wav({"channels": 1, "sample_rate": 16000}, struct.pack("<f", float("inf"))),
    ],
    ids=["vox", "low-rate", "surround", "truncated", "duration", "nonfinite"],
)
def test_reject_invalid_or_unsupported_wave(bad):
    with pytest.raises(ValueError):
        voice_curve(bad)


def _animation(magic=0x64AFDEFB, actor="speaker", short=False, static=False):
    """Construct two groups, both constant and animated, with independent offset evidence."""

    def text(value):
        return struct.pack("<I", len(value)) + value.encode("ascii")

    header = (
        struct.pack("<II", magic, 2)
        + text("class Animation")
        + struct.pack("<I", 0x50DD3154)
        + text("class Flags")
        + struct.pack("<II", 0x7B9CB6F9, 0)
        + struct.pack("<I", 20)
        + text("12345678.anm")
    )
    timing = [len(header)]
    body = bytearray(struct.pack("<fIII", 1.0, 0, 18, 2))
    for group, kind in enumerate(["Quaternion", "Vector3"]):
        body += text("class Compressed" + kind + "Keys") + struct.pack("<I", 9)
        bones = [
            f"{part}_{side}_LS"
            for part in ("cheek", "mouthCorner", "mouthUpper", "mouthLower")
            for side in ("L", "R")
        ] + ["jaw"]
        for i, bone in enumerate(bones):
            body += text(actor + "_" + bone) + struct.pack("<I", 512 * group)
            if group:
                body += struct.pack("<6f", -1, -2, -3, 1, 2, 3)
            if i == 0 or static:
                body += struct.pack("<ffH", 0.0, 0.0, 1 - group)
                if not group:
                    body += struct.pack("<HI", 0x8000, 0)
            else:
                timing.append(len(header) + len(body) + 4)
                body += struct.pack("<ffH", 0.0, 0.5 if short and i == 1 else 1.0, 3)
                body += b"".join(
                    struct.pack("<HI", tick, pose)
                    for tick, pose in ((0x8000, 1), (0xA000, 0x3F800000), (0xBFFF, 3))
                )
    struct.pack_into("<I", body, 4, len(body) - 4)
    plain = header + body
    try:
        return mbin_payload(plain, encrypt=True), plain, timing
    except ValueError as exc:
        if str(exc) != "telltale_codec_missing":
            raise
        pytest.skip("Optional legacy archive transform is not installed")


def _stretch(original, target):
    return retime_animation(
        original,
        voice_id="12345678",
        source_frames=40000,
        source_rate=32000,
        target_frames=target,
        target_rate=48000,
    )


@pytest.mark.parametrize("magic", [0x64AFDEFB, 0xEB794091, 0xFB4A1764])
def test_native_retime_changes_only_duration_words(magic):
    source, plain, timing = _animation(magic)
    animation = inspect_animation(source, voice_id="12345678")
    assert animation["retime_supported"] and animation["review_required"]
    assert animation["channels"] == 18 and len(animation["bones"]) == 9
    assert animation["active_channels"] == 16 and animation["keyframes"] == 49
    assert _stretch(source, 60000) == source
    result = _stretch(source, 72000)
    modified = inspect_animation(result, voice_id="12345678")
    assert modified["layout_sha256"] == animation["layout_sha256"]
    assert modified["duration"] == pytest.approx(1.2)
    expected = bytearray(plain)
    for position in timing:
        struct.pack_into("<f", expected, position, 1.2)
    assert mbin_payload(result) == expected


def test_native_binding_and_exceptions():
    raw, plain, positions = _animation()
    with pytest.raises(ValueError):
        inspect_animation(raw, voice_id="87654321")
    other, _, _ = _animation(actor="other")
    assert (
        inspect_animation(raw, voice_id="12345678")["layout_sha256"]
        != inspect_animation(other, voice_id="12345678")["layout_sha256"]
    )
    for exceptional in (_animation(short=True)[0], _animation(static=True)[0]):
        assert not inspect_animation(exceptional, voice_id="12345678")[
            "retime_supported"
        ]
        with pytest.raises(ValueError):
            _stretch(exceptional, 72000)
    for offset, fmt, value in (
        (positions[0], "f", float("nan")),
        (positions[1] + 4, "H", 65535),
        (positions[1] + 12, "H", 0x8000),
        (positions[1] + 18, "H", 0xBFFE),
    ):
        corrupt = bytearray(plain)
        struct.pack_into("<" + fmt, corrupt, offset, value)
        with pytest.raises(ValueError):
            _stretch(mbin_payload(bytes(corrupt), encrypt=True), 60000)
    for invalid in (raw[:-1], raw + b"!", b"6VSM" + raw[4:]):
        with pytest.raises(ValueError):
            _stretch(invalid, 60000)


def test_only_unique_voice_candidates():
    rows = [
        {"name": name}
        for name in (
            "12345678.anm",
            "12345678.ANM",
            "12345678.anm",
            "23456789.anm",
            "../99999999.anm",
            "１２３４５６７８.anm",
            "30000000_alt.anm",
        )
    ]
    assert animation_index(rows) == {"23456789": rows[3]}
