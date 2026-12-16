"""Synthetic counterexamples for identity, blinding, import and HTTP safety."""
import json
import re
import struct
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from said.review.audio import read_audio
from said.review.importer import evidence_adapter, import_cases
from said.review.server import make_server
from said.review.store import ReviewStore
from test_said_review import blind_hearing, hearing, payload, wav


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_individual_open_folder_keeps_manifest_identity(tmp_path):
    root = hearing(tmp_path)
    assert import_cases(root / "line-one")[0]["id"] == import_cases(root)[0]["id"]
    assert import_cases(root / "line-one")[0]["root"] == root


def test_individual_blind_folder_keeps_root_identity(tmp_path):
    root = blind_hearing(tmp_path)
    assert import_cases(root / "line-two")[0]["id"] == import_cases(root)[0]["id"]


def test_shallow_path_does_not_infer_lineage(tmp_path):
    shallow = Path(tmp_path.anchor) / "shallow"
    result, refs = evidence_adapter(shallow, [], {"A": tmp_path / "audio.wav"})
    assert refs == []
    assert result["candidates"]["A"]["status"] == "Origin not established"


def test_blind_http_play_only_returns_seconds(tmp_path):
    root = blind_hearing(tmp_path)
    wav(root / "line-two/A.wav", rate=24000)
    wav(root / "line-two/B.wav", rate=44100)
    store = ReviewStore([root]); ident = next(iter(store.cases))
    server = make_server(store, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(url) as response:
            token = re.search("const TOKEN='([a-f0-9]+)'", response.read().decode()).group(1)
        for label in ("A", "B"):
            request = Request(url + "/api/action", data=json.dumps({"case_id": ident, **payload(store, ident, "play", label=label)}).encode(),
                              headers={"Content-Type": "application/json", "X-Review-Token": token})
            with urlopen(request) as response:
                result = json.load(response)
            assert set(result["playback"]) == {"label", "start_s", "end_s", "gain_db", "speed", "loop", "scope", "level_mode"}
            assert not any(word in json.dumps(result) for word in ("start_frame", "end_frame", "sample_rate", "sha256"))
        assert [r["playback"]["end_frame"] for r in store.events()[0]] == [24000, 44100]
    finally:
        server.shutdown(); server.server_close(); thread.join()


@pytest.mark.parametrize("missing", ["A.wav", "B.wav", "original.wav"])
def test_missing_blind_input_only_blocks_affected_case(tmp_path, missing):
    root = blind_hearing(tmp_path)
    (root / "line-two" / missing).rename(root / "line-two" / (missing + ".disabled"))
    for label in ("original", "A", "B"):
        wav(root / "line-three" / (label + ".wav"))
    store = ReviewStore([root])
    assert len(store.cases) == 2
    by_line = {c["line"]: store.view(k) for k, c in store.cases.items()}
    assert by_line["line-two"]["blocked"]
    assert not by_line["line-three"]["blocked"]
    bad = next(k for k, c in store.cases.items() if c["line"] == "line-two")
    with pytest.raises(ValueError):
        store.append(bad, payload(store, bad, "decision", choice="A"))
    assert store.events()[0] == []


def test_subframe_play_rejected_without_writing_event(tmp_path):
    store = ReviewStore([hearing(tmp_path)]); ident = next(iter(store.cases))
    request = payload(store, ident, "play", label="A")
    request["settings"].update(window=[0, .00001], context_s=0)
    with pytest.raises(ValueError, match="sample"):
        store.append(ident, request)
    assert store.events()[0] == []


def test_same_basename_evidence_requires_full_path_and_pcm(tmp_path):
    root = tmp_path / "comparison"; root.mkdir()
    source = tmp_path / "stage-one/take.wav"; other = tmp_path / "stage-two/take.wav"
    wav(source, .1); wav(other, .2)
    pcm_hash = read_audio(source)[0]["sha256"]
    write_json(root / "evidence.json", {"candidates": [
        {"source": str(other), "pcm_sha256": pcm_hash, "observation": "Wrong candidate"},
        {"source": str(source), "pcm_sha256": pcm_hash, "observation": "Timing reviewed", "transcript": "excluded text"}]})
    result, refs = evidence_adapter(root, [{"path": "evidence.json"}], {"A": source})
    row = result["candidates"]["A"]
    assert len(row["evidence"]) == 1
    assert row["evidence"][0]["binding"] == "pcm-match"
    assert "approval remains separate" in row["status"]
    assert "excluded text" not in json.dumps(result)
    assert "Wrong candidate" not in json.dumps(result)
    assert refs[0]["path"] == str(root / "evidence.json")
    wav(source, .3)
    changed, _ = evidence_adapter(root, [{"path": "evidence.json"}], {"A": source})
    assert changed["candidates"]["A"]["evidence"][0]["binding"] == "pcm-mismatch"


@pytest.mark.parametrize("damage", ["valid", "legacy", "input_missing", "wrong_rate", "scope_without_result"])
def test_mix_evidence_requires_the_bound_sample_grid_and_scope(tmp_path, damage):
    from said.review.mix import verify

    root = tmp_path / "comparison"
    root.mkdir()
    target = tmp_path / "localized.wav"
    original, old_voice, new_voice = (tmp_path / name for name in ("original.wav", "old.wav", "new.wav"))
    for path, amplitude in ((target, .75), (original, .5), (old_voice, .25), (new_voice, .5)):
        wav(path, amplitude)
    receipt = verify(original, old_voice, target, new_voice)
    assert receipt["ok"]
    if damage == "legacy":
        receipt.pop("evidence_scope")
    elif damage == "input_missing":
        receipt["inputs"].pop("original_dialogue")
    elif damage == "wrong_rate":
        receipt["sample_rate"] *= 2
    elif damage == "scope_without_result":
        receipt["evidence_scope"] = "protected_pcm_residual_and_dialogue_scope"

    write_json(root / "evidence.json", {"candidates": [{
        "source": str(target), "pcm_sha256": receipt["inputs"]["localized_mix"],
        "findings": {"mix": receipt},
    }]})
    view, _ = evidence_adapter(root, [{"path": "evidence.json"}], {"A": target})
    declared, = view["candidates"]["A"]["evidence"]
    mix = declared.get("findings", {}).get("mix")
    if damage in {"valid", "legacy"}:
        assert mix["ok"] and mix["evidence_scope"] == "protected_pcm_residual"
    else:
        assert mix is None


def test_changed_evidence_blocks_existing_session(tmp_path):
    root = hearing(tmp_path)
    document = root / "evidence.json"
    write_json(document, {"candidates": []})
    manifest = root / "cases.json"
    rows = json.loads(manifest.read_text()); rows[0]["evidence"] = [{"path": "evidence.json"}]
    write_json(manifest, rows)
    store = ReviewStore([root]); ident = next(iter(store.cases))
    assert not store.view(ident)["blocked"]
    write_json(document, {"candidates": [], "revision": 2})
    assert store.view(ident)["blocked"]
    with pytest.raises(ValueError):
        store.append(ident, payload(store, ident, "decision", choice="A"))


@pytest.mark.parametrize("damage", ["missing", "invalid", "directory"])
def test_unreadable_evidence_source_only_blocks_affected_case(tmp_path, damage):
    root = hearing(tmp_path)
    manifest = root / "cases.json"
    rows = json.loads(manifest.read_text())
    healthy = {**rows[0], "line": "line-two", "candidates": dict(rows[0]["candidates"])}
    for label, value in [("original", .3), ("baseline", .1), ("candidate", .2)]:
        wav(root / "line-two" / (label + ".wav"), value)
    source = tmp_path / "unreadable.wav"
    if damage == "invalid":
        source.write_bytes(b"not a WAV")
    elif damage == "directory":
        source.mkdir()
    rows[0]["candidates"]["baseline"] = str(source)
    rows[0]["evidence"] = [{"path": "evidence.json"}]
    write_json(root / "evidence.json", {"candidates": [
        {"source": str(source), "pcm_sha256": "0" * 64, "observation": "Check source"}]})
    write_json(manifest, [rows[0], healthy])

    store = ReviewStore([root])
    by_line = {case["line"]: ident for ident, case in store.cases.items()}
    assert set(by_line) == {"line-one", "line-two"}
    bad, good = by_line["line-one"], by_line["line-two"]
    view = store.view(bad)
    assert view["blocked"]
    assert view["evidence"]["candidates"]["A"]["evidence"][0]["binding"] == "source-unreadable"
    with pytest.raises(ValueError):
        store.append(bad, payload(store, bad, "decision", choice="A"))
    assert not store.view(good)["blocked"]
    store.append(good, payload(store, good, "decision", choice="B"))
    assert ReviewStore([root]).view(good)["decided"]


def test_open_pair_titles_identify_each_candidate(tmp_path):
    root = hearing(tmp_path)
    rows = json.loads((root / "cases.json").read_text())
    rows[0]["candidates"]["third"] = rows[0]["candidates"]["candidate"]
    wav(root / "line-one/third.wav", .2)
    write_json(root / "cases.json", rows)
    store = ReviewStore([root])
    entries = store.state()["cases"]
    assert len(entries) == 3
    assert len({c["title"] for c in entries}) == 3
    assert all(" vs " in c["title"] for c in entries)


def test_equal_folder_names_have_separate_resume_and_decisions(tmp_path):
    first = blind_hearing(tmp_path / "first")
    second = blind_hearing(tmp_path / "second")
    output = tmp_path / "observations"
    store = ReviewStore([first, second], output=output)
    assert len(store.cases) == 2
    assert len({store.directory(c) for c in store.cases.values()}) == 2
    one, two = store.cases
    store.append(one, payload(store, one, "decision", choice="A"))
    resumed = ReviewStore([first, second], output=output)
    assert resumed.view(one)["decided"]
    assert not resumed.view(two)["decided"]
    assert "key" not in resumed.view(two)


def test_malformed_observation_is_reported_without_hiding_valid_history(tmp_path):
    store = ReviewStore([hearing(tmp_path)])
    ident = next(iter(store.cases))
    store.append(ident, payload(store, ident, "progress"))
    directory = store.directory(store.cases[ident])
    write_json(directory / "broken.json", {"schema": "said.listening-observation.v1"})
    assert len(store.events()[0]) == 1
    assert store.state()["warnings"]
    assert store.view(ident)["warnings"]


def test_export_preserves_binding_without_reading_blind_key(tmp_path):
    store = ReviewStore([blind_hearing(tmp_path)])
    ident = next(iter(store.cases))
    store.append(ident, payload(store, ident))
    exported = store.export()
    assert exported["schema"] == "said.listening-export.v1"
    assert exported["events"][0]["binding"]["audio"]["A"]["sha256"]
    assert "method-one" not in json.dumps(exported)
    assert "key" not in store.view(ident)


def test_corrupt_observation_warning_does_not_reveal_blind_paths(tmp_path):
    root = blind_hearing(tmp_path)
    store = ReviewStore([root], output=tmp_path / "hidden-method-name")
    ident = next(iter(store.cases))
    directory = store.directory(store.cases[ident])
    write_json(directory / "hidden-candidate-name.json", {"invalid": True})
    response = json.dumps({"state": store.state(), "view": store.view(ident)})
    assert "Unreadable observation" in response
    assert "hidden-method-name" not in response
    assert "hidden-candidate-name" not in response


def test_unreadable_key_preserves_stored_decision(tmp_path):
    root = blind_hearing(tmp_path)
    (root / "_key/key.json").write_text("invalid JSON", encoding="utf-8")
    store = ReviewStore([root]); ident = next(iter(store.cases))
    result = store.append(ident, payload(store, ident, "decision", choice="unsure"))
    assert result["view"]["decided"]
    assert "unreadable" in result["view"]["key"]["warning"]
    assert len(ReviewStore([root]).events()[0]) == 1


@pytest.mark.parametrize("invalid", ["nonfinite", "length", "data", "extensible"])
def test_malformed_audio_blocks_only_its_case(tmp_path, invalid):
    root = blind_hearing(tmp_path)
    path = root / "line-two/A.wav"
    raw = bytearray(path.read_bytes())
    if invalid == "nonfinite":
        raw[44:48] = struct.pack("<f", float("nan"))
    elif invalid == "length":
        raw[4:8] = struct.pack("<I", 1)
    elif invalid == "data":
        raw[36:40] = b"none"
    else:
        raw[20:22] = struct.pack("<H", 65534)
    path.write_bytes(raw)
    store = ReviewStore([root]); ident = next(iter(store.cases))
    view = store.view(ident)
    assert view["blocked"]
    assert "key" not in view
    assert any("A:" in warning for warning in view["warnings"])
    with pytest.raises(ValueError):
        store.append(ident, payload(store, ident, "decision", choice="A"))


def test_source_and_copies_remain_unchanged_after_decision(tmp_path):
    root = hearing(tmp_path)
    store = ReviewStore([root]); ident = next(iter(store.cases))
    sources = [*store.cases[ident]["files"].values(), *store.cases[ident]["sources"].values(), root / "cases.json"]
    before = {path: path.read_bytes() for path in sources}
    store.append(ident, payload(store, ident, "play", label="B"))
    store.append(ident, payload(store, ident, "decision", choice="equal"))
    assert {path: path.read_bytes() for path in sources} == before


@pytest.mark.parametrize("relative", ["../evidence.json", "_key/key.json"])
def test_evidence_declaration_cannot_escape_or_read_blind_keys(tmp_path, relative):
    root = tmp_path / "comparison"; root.mkdir()
    with pytest.raises(ValueError):
        evidence_adapter(root, [{"path": relative}], {})


@pytest.mark.parametrize("host,origin", [("evil.invalid", None), (None, "https://evil.invalid")])
def test_cross_origin_actions_are_rejected(tmp_path, host, origin):
    store = ReviewStore([blind_hearing(tmp_path)])
    server = make_server(store, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(url) as response:
            token = re.search("const TOKEN='([a-f0-9]+)'", response.read().decode()).group(1)
        ident = next(iter(store.cases))
        headers = {"Content-Type": "application/json", "X-Review-Token": token}
        if host:
            headers["Host"] = host
        if origin:
            headers["Origin"] = origin
        request = Request(url + "/api/action", data=json.dumps({"case_id": ident, **payload(store, ident)}).encode(), headers=headers)
        with pytest.raises(HTTPError) as error:
            urlopen(request)
        assert error.value.code == 403
        assert store.events()[0] == []
    finally:
        server.shutdown(); server.server_close(); thread.join()
