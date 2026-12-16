"""Synthetic audio fixtures for local listening observations."""
import hashlib
import json
import re
import struct
import subprocess
import sys
import threading
import wave
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from said.review.server import make_server
from said.review.audio import read_audio
from said.review.store import ReviewStore, defaults


def wav(path, value=0.1, *, rate=8000, tag=b""):
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = struct.pack("<f", value) * rate
    body = struct.pack("<4sIHHIIHH4sI", b"fmt ", 16, 3, 1, rate, rate * 4, 4, 32, b"data", len(pcm)) + pcm
    if tag:
        body += b"LIST" + struct.pack("<I", len(tag)) + tag + b"\0" * (len(tag) % 2)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body)


@pytest.mark.parametrize("difference,changed_frames,first_changed_frame", [
    ("dialogue_only", 0, None),
    ("remove_other_voice", 2, 1),
    ("move_effect", 2, 4),
    ("swap_channels", 3, 1),
    ("one_lsb_drift", 1, 0),
    ("shorten_mix", None, None),
    ("change_speaker_layout", None, None),
    ("conflicting_dialogue_layouts", None, None),
    ("matching_dialogue_layouts", 0, None),
    ("no_protected_signal", 0, None),
])
def test_verify_mix_black_box(tmp_path, difference, changed_frames, first_changed_frame):
    dialogue = [(0, 0), (300, 300), (600, 600), (300, 300), (0, 0), (0, 0)]
    replacement = [(0, 0), (-600, -600), (750, 750), (-500, -500), (0, 0), (0, 0)]
    atmosphere = [(100, 100)] * 6
    other_voice = [(0, 0), (120, 0), (190, 0), (0, 0), (0, 0), (0, 0)]
    effect = [(0, 0), (0, 0), (0, 0), (0, 0), (0, 500), (0, 0)]

    def mix(*stems):
        return [tuple(map(sum, zip(*frame))) for frame in zip(*stems)]

    stock_bed = mix(atmosphere, other_voice, effect)
    localized_bed = stock_bed
    if difference == "remove_other_voice":
        localized_bed = mix(atmosphere, effect)
    elif difference == "move_effect":
        localized_bed = mix(atmosphere, other_voice, [effect[-1], *effect[:-1]])
    elif difference == "swap_channels":
        localized_bed = [(right, left) for left, right in stock_bed]
    elif difference == "no_protected_signal":
        stock_bed = localized_bed = [(0, 0)] * 6

    target = mix(localized_bed, replacement)
    if difference == "shorten_mix":
        target = target[:-1]
    elif difference == "one_lsb_drift":
        left, right = target[0]
        target[0] = (left + 1, right)
    audio = {
        "original-mix": mix(stock_bed, dialogue),
        "original-dialogue": dialogue,
        "localized-mix": target,
        "replacement-dialogue": replacement,
    }
    args = [sys.executable, "-B", "-m", "said", "review", "verify-mix"]
    before = {}
    for stem, frames in audio.items():
        path = tmp_path / (stem + ".wav")
        pcm = b"".join(struct.pack("<hh", *frame) for frame in frames)
        mask = None
        if difference == "change_speaker_layout":
            mask = 0x30 if stem == "localized-mix" else 0x03
        elif difference in {"conflicting_dialogue_layouts", "matching_dialogue_layouts"} and stem.endswith("-dialogue"):
            mask = 0x30 if difference == "conflicting_dialogue_layouts" and stem == "replacement-dialogue" else 0x03
        if mask is not None:
            subtype = bytes.fromhex("0100000000001000800000aa00389b71")
            fmt = struct.pack("<HHIIHHHHI", 65534, 2, 48000, 192000, 4, 16, 22, 16, mask) + subtype
            body = b"WAVE" + struct.pack("<4sI", b"fmt ", len(fmt)) + fmt
            body += struct.pack("<4sI", b"data", len(pcm)) + pcm
            path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
        else:
            with wave.open(str(path), "wb") as file:
                file.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
                file.writeframes(pcm)
        before[path] = path.read_bytes()
        args.extend(("--" + stem, str(path)))

    completed = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert completed.returncode == (0 if difference in {"dialogue_only", "matching_dialogue_layouts"} else 1), completed.stderr
    result = json.loads(completed.stdout)
    assert not completed.stderr
    assert {path: path.read_bytes() for path in tmp_path.iterdir()} == before
    if difference == "shorten_mix":
        assert "sample grid" in result["error"]["message"]
        return
    if difference in {"change_speaker_layout", "conflicting_dialogue_layouts"}:
        assert "speaker layout" in result["error"]["message"]
        return
    assert result["evidence_scope"] == "protected_pcm_residual"
    assert result["protected_signal_present"] == (difference != "no_protected_signal")
    assert result["changed_frames"] == changed_frames
    assert result["first_changed_frame"] == first_changed_frame
    assert len(result["inputs"]) == 4
    if difference == "one_lsb_drift":
        assert result["max_absolute_difference"] == 1 / 32768


def test_verify_mix_detects_float32_cancellation(tmp_path):
    tiny = 2 ** -100
    audio = {
        "original-mix": (tiny, 0.25, 0.25, 0.125),
        "original-dialogue": (-0.5, 0.125, 0.125, 0.0),
        "localized-mix": (0.0, 0.25, 0.5, 0.125),
        "replacement-dialogue": (-0.5, 0.125, 0.375, 0.0),
    }
    args = [sys.executable, "-B", "-m", "said", "review", "verify-mix"]
    for stem, samples in audio.items():
        path = tmp_path / (stem + ".wav")
        pcm = struct.pack("<4f", *samples)
        fmt = struct.pack("<4sIHHIIHH4sI", b"fmt ", 16, 3, 2, 48000, 384000, 8, 32, b"data", len(pcm))
        body = b"WAVE" + fmt + pcm
        path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
        args.extend(("--" + stem, str(path)))

    completed = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert completed.returncode == 1, completed.stdout
    assert not completed.stderr
    report = json.loads(completed.stdout)
    assert report["protected_signal_present"]
    assert report["changed_frames"] == 1
    assert report["first_changed_frame"] == 0
    assert report["max_absolute_difference"] == tiny


def hearing(tmp_path):
    root = tmp_path / "hearing"
    first, second = tmp_path / "stage-one/take.wav", tmp_path / "stage-two/take.wav"
    wav(first, .1)
    wav(second, .2)
    wav(root / "line-one/original.wav", .3)
    wav(root / "line-one/baseline.wav", .1)
    wav(root / "line-one/candidate.wav", .2)
    (root / "cases.json").write_text(json.dumps([{"line": "line-one", "candidates": {"baseline": str(first), "candidate": str(second)},
                                                   "window_s": [.2, .4], "question": "Compare"}]), encoding="utf-8")
    return root


def blind_hearing(tmp_path):
    root = tmp_path / "blind"
    for label, value in [("original", .1), ("A", .2), ("B", .3)]:
        wav(root / "line-two" / (label + ".wav"), value, tag=b"private-method-file-and-metrics")
    keys = root / "_key"
    keys.mkdir()
    (keys / "key.json").write_text(json.dumps({"line-two": {"A": "method-one", "B": "method-two"},
                                                     "line-other": {"A": "other-case-secret", "B": "another-secret"}}), encoding="utf-8")
    return root


def payload(store, ident, kind="progress", **extra):
    return {"version": store.view(ident)["version"], "kind": kind, "settings": defaults(store.cases[ident]), **extra}


def test_same_basename_different_round_and_pcm_identity(tmp_path):
    root = hearing(tmp_path)
    s = ReviewStore([root]); case = next(iter(s.cases.values()))
    snap = s.snapshot(case)
    assert case["sources"]["A"].name == case["sources"]["B"].name
    assert snap["sources"]["A"]["sha256"] != snap["sources"]["B"]["sha256"]
    assert snap["sources"]["A"]["path"] != snap["sources"]["B"]["path"]
    one = tmp_path / "tag1.wav"; two = tmp_path / "tag2.wav"
    wav(one, tag=b"timestamp-1"); wav(two, tag=b"timestamp-2")
    a, served = read_audio(one); b, _ = read_audio(two)
    assert a["sha256"] == b["sha256"]
    assert b"timestamp" not in served
    assert a["sha256"] == hashlib.sha256(struct.pack("<II", 8000, 1) + struct.pack("<f", .1) * 8000).hexdigest()


def test_replacement_does_not_inherit_judgment_and_history_survives(tmp_path):
    root = hearing(tmp_path); s = ReviewStore([root]); ident = next(iter(s.cases))
    old = payload(s, ident, "decision", choice="A")
    s.append(ident, old)
    wav(root / "line-one/candidate.wav", .4)
    wav(tmp_path / "stage-two/take.wav", .4)
    with pytest.raises(ValueError, match="replaced"):
        s.append(ident, old)
    v = ReviewStore([root]).view(ident)
    assert not v["decided"] and v["history"][0]["current"] is False
    assert v["history"][0]["binding"]["audio"]["B"]["sha256"] != v["audio"]["B"]["sha256"]
    assert any("does not apply" in w for w in v["warnings"])
    assert not v["blocked"]
    s.append(ident, payload(s, ident, "decision", choice="B"))
    assert s.view(ident)["decided"] and len(s.view(ident)["history"]) == 2


def test_resume_started_case_including_note_window_and_level_mode(tmp_path):
    root = hearing(tmp_path); blind = blind_hearing(tmp_path)
    s = ReviewStore([root, blind]); ident = next(k for k, c in s.cases.items() if c["blind"])
    p = payload(s, ident)
    p["settings"].update(note="synthetic observation", window=[.1, .6], context_s=.1, level_mode="manual",
                          gains_db={"O": -2, "A": 0, "B": -3})
    s.append(ident, p)
    after = ReviewStore([root, blind])
    assert after.state()["selected"] == ident
    assert after.view(ident)["settings"] == p["settings"]
    assert not after.view(ident)["decided"]


def test_blind_never_reads_keys_until_current_decision(tmp_path, monkeypatch):
    root = blind_hearing(tmp_path); s = ReviewStore([root]); ident = next(iter(s.cases))
    import said.review.store as module
    calls = []
    original = module.reveal_key

    def observe(case, *, path_guard=None):
        calls.append(case["line"])
        return original(case, path_guard=path_guard)

    monkeypatch.setattr(module, "reveal_key", observe)
    before = json.dumps(s.view(ident)); audio = s.audio(ident, "A", s.view(ident)["version"])
    assert not calls
    for forbidden in ["method-one", "method-two", "A.wav", "sha256", "sample_rate", "private-method", "other-case"]:
        assert forbidden not in before
    assert b"private-method" not in audio
    result = s.append(ident, payload(s, ident, "decision", choice="unsure"))
    assert calls == ["line-two"]
    assert result["view"]["key"]["mapping"]["A"] == "method-one"
    assert "other-case-secret" not in json.dumps(result)
    wav(root / "line-two/A.wav", .4)
    assert "key" not in s.view(ident)
    assert calls == ["line-two"]


def test_level_mode_excerpt_and_listening_order_recorded(tmp_path):
    s = ReviewStore([hearing(tmp_path)]); ident = next(iter(s.cases))
    p = payload(s, ident, "play", label="B")
    p["settings"].update(level_mode="manual", gains_db={"O": -1, "A": 0, "B": -6}, context_s=.1)
    result = s.append(ident, p)
    playback = result["playback"]
    assert playback["gain_db"] == -6 and playback["level_mode"] == "manual"
    assert playback["start_frame"] == 800 and playback["end_frame"] == 4000
    assert playback["speed"] == 1
    decision = s.append(ident, {**p, "kind": "decision", "choice": "equal"})
    assert decision["view"]["history"][0]["listening_order"][0]["event_id"] == result["event_id"]
    assert decision["view"]["history"][0]["listening_order"][0]["gain_db"] == -6


def test_missing_file_and_changed_artifact_visible_and_fail_closed(tmp_path):
    root = hearing(tmp_path); s = ReviewStore([root]); ident = next(iter(s.cases))
    p = payload(s, ident, "decision", choice="B")
    wav(tmp_path / "stage-two/take.wav", .4)
    assert any("no longer matches" in w for w in s.view(ident)["warnings"])
    with pytest.raises(ValueError):
        s.append(ident, p)
    (root / "line-one/candidate.wav").rename(root / "line-one/_missing.wav")
    assert any("unreadable" in w for w in s.view(ident)["warnings"])
    manifest = root / "cases.json"
    manifest.write_text(manifest.read_text() + "\n")
    assert any("Artifact changed" in w for w in s.view(ident)["warnings"])


def test_pcm16_and_float_wav_have_same_working_identity(tmp_path):
    import wave
    pcm = tmp_path / "pcm.wav"
    with wave.open(str(pcm), "wb") as stream:
        stream.setparams((1, 2, 8000, 8000, "NONE", "not compressed"))
        stream.writeframes(struct.pack("<h", 8192) * 8000)
    floating = tmp_path / "float.wav"; wav(floating, .25)
    assert read_audio(pcm)[0]["sha256"] == read_audio(floating)[0]["sha256"]


@pytest.mark.parametrize("change", [
    {"window": [1, 0]}, {"context_s": float("nan")}, {"gains_db": {"O": 0, "A": 1, "B": 0}},
    {"level_mode": "native", "gains_db": {"O": -1, "A": 0, "B": 0}}, {"scope": "stretch"},
])
def test_invalid_playback_modes_rejected(tmp_path, change):
    s = ReviewStore([hearing(tmp_path)]); ident = next(iter(s.cases)); p = payload(s, ident)
    p["settings"].update(change)
    with pytest.raises(ValueError):
        s.append(ident, p)


def test_http_loopback_session_and_opaque_audio(tmp_path):
    s = ReviewStore([blind_hearing(tmp_path)])
    server = make_server(s, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        assert server.server_address[0] == "127.0.0.1"
        with urlopen(url + "/") as r:
            page = r.read().decode(); assert r.headers["Cache-Control"] == "no-store"
        token = re.search("const TOKEN='([a-f0-9]+)'", page).group(1)
        ident = next(iter(s.cases))
        with urlopen(url + "/api/case/" + ident) as r:
            before = r.read().decode(); v = json.loads(before)
        assert "method-one" not in before and "A.wav" not in before
        p = {"case_id": ident, **payload(s, ident, "decision", choice="neither")}
        request = Request(url + "/api/action", data=json.dumps(p).encode(), headers={"Content-Type": "application/json"})
        with pytest.raises(HTTPError) as error:
            urlopen(request)
        assert error.value.code == 403
        request.add_header("X-Review-Token", token)
        with urlopen(request) as r:
            assert json.load(r)["view"]["decided"]
        with urlopen(url + "/audio/" + ident + "/A?version=" + v["version"]) as r:
            assert b"private-method" not in r.read()
        with pytest.raises(HTTPError):
            urlopen(Request(url + "/", headers={"Host": "evil.invalid"}))
    finally:
        server.shutdown(); server.server_close(); thread.join()


@pytest.mark.parametrize("rate,start", [(48_000, 12_010), (44_100, 12_005)])
def test_original_playback_keeps_exact_source_frames(tmp_path, rate, start):
    stop = start + 500
    source = tmp_path / "test-line/original.wav"
    wav(source, rate=rate)
    window = [start / rate, stop / rate]
    (tmp_path / "cases.json").write_text(json.dumps([
        {"line": "test-line", "playback_only": True, "window_s": window}
    ]), encoding="utf-8")
    store = ReviewStore([tmp_path])
    ident = next(iter(store.cases))
    with make_server(store, 0) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with urlopen(url + "/") as response:
                token = re.search("const TOKEN='([a-f0-9]+)'", response.read().decode()).group(1)
            settings = {**defaults(store.cases[ident]), "context_s": 0}
            action = {"case_id": ident, **payload(store, ident, "play", label="O", settings=settings)}

            def post(value):
                request = Request(url + "/api/action", data=json.dumps(value).encode(),
                                  headers={"Content-Type": "application/json", "X-Review-Token": token})
                with urlopen(request) as response:
                    return json.load(response)["playback"]

            def frames(playback):
                return playback["start_frame"], playback["end_frame"]

            assert frames(post(action)) == (start, stop)
            assert frames(post({**action, "window_frames": [rate - 1, rate]})) == (rate - 1, rate)
            for value in ([-1, stop], [start, start], [start, rate + 1], [float(start), stop]):
                with pytest.raises(HTTPError) as error:
                    post({**action, "window_frames": value})
                assert error.value.code == 409
            with pytest.raises(HTTPError) as error:
                post({**action, "settings": {**settings, "context_s": 0.25}, "window_frames": [start, stop]})
            assert error.value.code == 409
            with urlopen(f"{url}/audio/{ident}/O?version={action['version']}") as response:
                assert response.read() == source.read_bytes()
        finally:
            server.shutdown()
            thread.join(timeout=3)
