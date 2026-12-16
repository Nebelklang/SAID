"""Black-box checks for isolated stereo, 5.1 and 7.1 dialogue movement."""
import hashlib
import json
import struct
import subprocess
import sys

import pytest


START = 123456
WINDOW = 16
SPEAKERS = {
    0x03F: ("FL", "FR", "FC", "LFE", "BL", "BR"),
    0x60F: ("FL", "FR", "FC", "LFE", "SL", "SR"),
    0x63F: ("FL", "FR", "FC", "LFE", "BL", "BR", "SL", "SR"),
}


def _wav(path, mask, rows, *, rate=800, junk=False):
    channels = len(rows[0])
    if mask is None:
        fmt = struct.pack("<HHIIHH", 1, channels, rate, rate * channels * 2, channels * 2, 16)
    else:
        fmt = struct.pack("<HHIIHHHHI", 65534, channels, rate, rate * channels * 2, channels * 2,
                          16, 22, 16, mask) + bytes.fromhex("0100000000001000800000aa00389b71")
    data = b"".join(struct.pack("<" + "h" * channels, *row) for row in rows)
    body = b"WAVE" + struct.pack("<4sI", b"fmt ", len(fmt)) + fmt
    body += struct.pack("<4sI", b"data", len(data)) + data
    if junk:
        body += b"JUNK\x02\0\0\0\0\0"
    raw = b"RIFF" + struct.pack("<I", len(body)) + body
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def _stem(layout, movement, carrier, *, lfe=0):
    return [
        tuple(lfe if name == "LFE" else carrier[i % len(carrier)] * ((name == "FC") + 3 * (name == direction))
              for name in layout)
        for direction in movement for i in range(WINDOW)
    ]


def _compare(tmp_path, original, replacement, original_pin, replacement_pin, *extra):
    args = [sys.executable, "-B", "-m", "said", "review", "verify-dialogue-spatial",
            "--original-dialogue", str(original), "--original-dialogue-sha256", original_pin,
            "--replacement-dialogue", str(replacement), "--replacement-dialogue-sha256", replacement_pin,
            "--start-sample", str(START), "--max-distance", "0.05", *extra]
    before = {path: path.read_bytes() for path in tmp_path.iterdir()}
    completed = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert completed.returncode in (0, 1)
    assert not completed.stderr
    assert before == {path: path.read_bytes() for path in tmp_path.iterdir()}
    return completed.returncode, json.loads(completed.stdout)


@pytest.mark.parametrize("mask", SPEAKERS)
@pytest.mark.parametrize("case", ["same", "reversed", "static", "late", "silent"])
def test_dialogue_movement_cli(tmp_path, mask, case):
    layout = SPEAKERS[mask]
    left, right = ("SL", "SR") if "SL" in layout else ("BL", "BR")
    route = ["FL", "FR", right, left] * 2
    source = _stem(layout, route, [100, -500, 300, -400])
    silence = [(0,) * len(layout)] * WINDOW
    orig_rows = silence + source + silence
    if case == "same":
        replacement_rows = silence + _stem(layout, route, [-200, 150, 100, -300], lfe=200) + silence
    elif case == "reversed":
        # Reordering whole windows preserves every channel's aggregate energy exactly.
        replacement_rows = silence + _stem(layout, route[::-1], [100, -500, 300, -400]) + silence
        powers = lambda rows: tuple(sum(value * value for value in column) for column in zip(*rows))
        assert powers(orig_rows) == powers(replacement_rows)
    elif case == "static":
        replacement_rows = silence + _stem(layout, ["FC"] * len(route), [200, -150]) + silence
    elif case == "late":
        replacement_rows = silence * 2 + source
    else:
        replacement_rows = silence * (len(route) + 2)

    original, replacement = tmp_path / "source.wav", tmp_path / "replacement.wav"
    a = _wav(original, mask, orig_rows)
    b = _wav(replacement, mask, replacement_rows)
    exit_code, report = _compare(tmp_path, original, replacement, a, b)
    assert exit_code == (0 if case == "same" else 1)
    assert report["schema"] == "said.review.dialogue_spatial.v1"
    assert report["evidence_scope"] == "dialogue_channel_energy_trajectory"
    assert report["channel_mask"] == mask and report["speaker_order"] == list(layout)
    assert report["sample_rate"] == 800 and report["window_samples"] == WINDOW
    assert report["start_sample"] == START and report["end_sample"] == START + len(orig_rows)
    assert report["inputs"]["original_dialogue"]["file_sha256"] == a
    assert report["inputs"]["replacement_dialogue"]["file_sha256"] == b
    assert report["inputs"]["original_dialogue"]["pcm_sha256"] != report["inputs"]["replacement_dialogue"]["pcm_sha256"]
    distance, coverage = report["directional_distance"], report["coverage"]
    if case == "same":
        assert report["status"] == "within_limit"
        assert distance["maximum"] == pytest.approx(0.0, abs=1e-12)
        assert coverage["joint_active_windows"] == coverage["active_union_windows"] == 8
        assert report["lfe_rms"]["original_dialogue"] == 0
        assert report["lfe_rms"]["replacement_dialogue"] > 0
    elif case in {"reversed", "static"}:
        assert report["status"] == "distance_exceeded"
        assert distance["maximum"] == pytest.approx(0.9)
        assert distance["first_exceeding_start_sample"] == START + WINDOW
    elif case == "late":
        assert report["status"] == "incomplete_activity"
        assert coverage["joint_active_windows"] == 7 and coverage["active_union_windows"] == 9
        assert coverage["first_unmatched_start_sample"] == START + WINDOW
        assert distance["maximum"] == pytest.approx(0.9)
    else:
        assert report["status"] == "incomplete_activity"
        assert coverage["joint_active_windows"] == 0 and coverage["active_union_windows"] == 8
        assert distance["maximum"] is None


@pytest.mark.parametrize("case", ["swap_side_back", "wrong_mask", "missing_mask", "missing_counterpart",
                                  "stale_byte_pin", "rate", "shorter", "same_file", "partial_window",
                                  "lfe_only", "wrong_channel_count"])
def test_dialogue_movement_input_controls(tmp_path, case):
    mask = 0x63F if case == "swap_side_back" else 0x03F
    layout = SPEAKERS[mask]
    original, replacement = tmp_path / "source.wav", tmp_path / "replacement.wav"
    a_rows = _stem(layout, ["BR", "BL", "FR"], [300, -100])
    b_rows = a_rows
    target_mask, rate = mask, 800
    if case == "swap_side_back":
        b_rows = _stem(layout, ["SR", "SL", "FR"], [300, -100])
    elif case == "wrong_mask":
        target_mask = 0x60F  # The same PCM bytes now name different speakers.
    elif case == "missing_mask":
        target_mask = 0
    elif case == "wrong_channel_count":
        mask = target_mask = 0x63F
    elif case == "rate":
        rate = 1600
    elif case == "shorter":
        b_rows = b_rows[:-1]
    elif case == "partial_window":
        b_rows = a_rows = a_rows[:-2]
    elif case == "lfe_only":
        a_rows = _stem(layout, ["FL"] * 3, [0], lfe=600)
        b_rows = _stem(layout, ["FL"] * 3, [0], lfe=300)
    a = _wav(original, mask, a_rows)
    b = "0" * 64 if case == "missing_counterpart" else _wav(replacement, target_mask, b_rows, rate=rate)
    if case == "stale_byte_pin":
        assert b != _wav(replacement, target_mask, b_rows, junk=True)
    if case == "same_file":
        replacement = original
    status, report = _compare(tmp_path, original, replacement, a, b)
    if case == "swap_side_back":
        assert status == 1 and report["status"] == "distance_exceeded"
        assert report["directional_distance"]["maximum"] == pytest.approx(0.9)
    elif case == "partial_window":
        assert status == 0 and report["status"] == "within_limit"
        assert report["coverage"]["joint_active_windows"] == 3 and report["frames"] == 46
    elif case == "lfe_only":
        assert status == 1 and report["status"] == "incomplete_activity"
        assert report["coverage"]["active_union_windows"] == 0
        assert report["lfe_rms"]["original_dialogue"] == 600 / 32768
        assert report["lfe_rms"]["replacement_dialogue"] == 300 / 32768
    else:
        assert status == 1 and report["ok"] is False
        assert "evidence_scope" not in report
        expected = {"wrong_mask": "speaker layout", "missing_mask": "speaker layout",
                    "wrong_channel_count": "speaker layout",
                    "stale_byte_pin": "SHA-256 pin", "rate": "sample grid", "shorter": "sample grid",
                    "same_file": "separate original and replacement"}
        if case in expected:
            assert expected[case] in report["error"]["message"]


@pytest.mark.parametrize("case", ["same_route_other_voice", "fixed_center", "untagged_unconfirmed",
                                  "untagged_confirmed", "mixed_tagged_confirmed", "conflicting_mask",
                                  "untagged_surround"])
def test_stereo_dialogue_movement_cli(tmp_path, case):
    original, replacement = tmp_path / "source.wav", tmp_path / "replacement.wav"
    original_mask = target_mask = 0x3
    order = ("FL", "FR")
    if case == "untagged_surround":
        order = SPEAKERS[0x03F]
        original_mask = target_mask = None
    route = ["FL", "FL", "FR", "FR"]
    a_rows = _stem(order, route, [100, -500, 300, -400])
    b_rows = _stem(order, route, [-200, 150, 100, -300])
    if case == "fixed_center":
        b_rows = [(value, value) for value in (200, -150) * (WINDOW * len(route) // 2)]
    elif case in {"untagged_unconfirmed", "untagged_confirmed"}:
        original_mask = target_mask = None
    elif case == "mixed_tagged_confirmed":
        target_mask = None
    elif case == "conflicting_mask":
        target_mask = 0x30
    flags = ["--confirm-stereo-lr"] if case in {
        "untagged_confirmed", "mixed_tagged_confirmed", "conflicting_mask", "untagged_surround"} else []
    a, b = _wav(original, original_mask, a_rows), _wav(replacement, target_mask, b_rows)
    status, report = _compare(tmp_path, original, replacement, a, b, *flags)
    if case in {"untagged_unconfirmed", "conflicting_mask", "untagged_surround"}:
        assert status == 1 and "speaker layout" in report["error"]["message"]
        return
    assert report["channel_mask"] == 0x3 and report["speaker_order"] == ["FL", "FR"]
    assert report["coverage"]["joint_active_windows"] == 4 and report["lfe_rms"] is None
    for role, mask in (("original_dialogue", original_mask), ("replacement_dialogue", target_mask)):
        assert report["inputs"][role]["declared_channel_mask"] == mask
        expected = "wave_channel_mask" if mask is not None else "external_stereo_confirmation"
        assert report["inputs"][role]["channel_order_evidence"] == expected
    if case == "fixed_center":
        assert status == 1 and report["status"] == "distance_exceeded"
        assert report["directional_distance"]["maximum"] == pytest.approx(0.5)
    else:
        assert status == 0 and report["directional_distance"]["maximum"] == pytest.approx(0.0)
        assert report["inputs"]["original_dialogue"]["pcm_sha256"] != report["inputs"]["replacement_dialogue"]["pcm_sha256"]
