import json
import pytest
from said.text.timed_sidecar import render
from said.dialogue.subtitles import parse_cues
from said.ui import audiobook


def test_translator_cache_rechecks_replaced_model(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import pytest
    from said.ui import print_workspace as ui
    from said.text import print_translation as mt

    root = tmp_path.resolve()
    name = "config.json"
    config = root / name
    config.write_bytes(b"ok")
    calls = []
    def load(path):
        calls.append(path)
        if config.read_bytes() != b"ok":
            raise mt.ModelFileError(name)
        return len(calls)

    monkeypatch.delenv("SAID_PRINT_NLLB", raising=False)
    monkeypatch.setattr(ui, "_translation_path", lambda: str(root))
    monkeypatch.setattr(mt, "WEIGHTS", {name:(2,"")})
    monkeypatch.setattr(mt, "CpuTranslator", load)
    projects = SimpleNamespace()
    def translate():
        return ui._local_translation(projects, {"noncommercial":True}, lambda model: model)
    assert translate() == translate() == 1
    replacement = root / "new"
    replacement.write_bytes(b"no")
    replacement.replace(config)
    with pytest.raises(ui.TranslationUnavailable) as failure:
        translate()
    assert failure.value.details == {"reason":"translation_file", "file":name}
    assert projects._print_translator == (None,None)
    config.write_bytes(b"ok")
    assert translate() == 3
    with pytest.raises(ui.TranslationUnavailable) as invalid:
        ui._local_translation(projects, {"noncommercial":True}, lambda _: int("invalid"))
    assert invalid.value.reason == "translation_unavailable"


def test_subtitle_issue_survives_reload_and_success_wins(tmp_path, monkeypatch):
    from said.ui import text_editor as editor
    from said.text import print_translation as mt

    monkeypatch.setattr(editor.job, "config", lambda root: {
        "source": {"sha256": "a" * 64}, "source_locale": "en", "target_locale": "de"})
    rows = [{"id": "cue", "source": "Good morning"}]
    root = tmp_path.resolve()
    def read():
        issues = {}
        return editor._suggestions(root, rows, issues=issues), issues

    editor._suggestions(root, rows, failures={"cue": "incomplete"})
    assert read() == ({}, {"cue": "incomplete"})
    with monkeypatch.context() as change:
        change.setattr(mt, "REVISION", "other")
        assert read() == ({}, {})
    with monkeypatch.context() as change:
        change.setattr(editor, "_DRAFT_CHECK", 2)
        assert read() == ({}, {})
    rows[0]["source"] = "Good evening"
    assert read() == ({}, {})
    rows[0]["source"] = "Good morning"
    editor._suggestions(root, rows, {"cue": "Guten Morgen"})
    editor._suggestions(root, rows, failures={"cue": "empty"})
    assert read() == ({"cue": "Guten Morgen"}, {})


def test_partial_subtitle_batch_preserves_alignment_and_strict_print_mode():
    from types import SimpleNamespace
    from said.text.print_translation import CpuTranslator

    cpu = CpuTranslator.__new__(CpuTranslator)
    cpu.tokenizer = SimpleNamespace(
        encode=lambda text, **kw: SimpleNamespace(tokens=text.split()),
        token_to_id=lambda token: token,
        decode=lambda ids, **kw: " ".join(ids),
    )
    calls = []

    def translate(encoded, **kwargs):
        calls.append(encoded)
        return [SimpleNamespace(hypotheses=[["deu_Latn", line[1]] if line[1] != "bad" else []])
                for line in encoded]

    cpu.model = SimpleNamespace(translate_batch=translate)
    long_line = " ".join(["go"] * 191)
    rejected = {}
    assert cpu.translate([long_line, "</s>"], rejected=rejected) == {}
    assert not calls
    assert cpu.translate(["one", long_line, "bad", "two", "one"], rejected=rejected) == {
        "one": "one", "two": "two"}
    assert rejected == {long_line: "too_long", "</s>": "reserved_tokens", "bad": "incomplete"}
    assert len(calls) == 1 and len(calls[0]) == 3
    with pytest.raises(ValueError, match="Invalid source tokens"):
        cpu.translate(["one", long_line])
    with pytest.raises(ValueError, match="Incomplete translation"):
        cpu.translate(["bad"])


@pytest.mark.parametrize("fmt", ["srt", "vtt"])
def test_sidecar_preserves_text_time_and_overlap(fmt):
    text = "Please get the lights, and I will open the door for you."
    rows = [{"start_ms":125, "end_ms":3100, "text":text},
            {"start_ms":3000, "end_ms":4050, "text":"A & B <C>"},
            {"start_ms":7200123, "end_ms":7202210, "text":"右へ進んでください。"}]
    data, checks = render(json.dumps(rows).encode(), fmt)
    result = parse_cues(data, "webvtt" if fmt=="vtt" else fmt)
    assert checks == {"wide":0, "fast":1, "overlap":1}
    assert result[0]["text"].count("\n") == 1
    for original, row in zip(rows,result,strict=True):
        assert original["text"] == row["text"].replace("\n"," ")
        assert (original["start_ms"],original["end_ms"]) == (row["start_ms"],row["end_ms"])


@pytest.mark.parametrize("start,end", [(12,12),(-1,15),(False,200),(2,1)])
def test_bad_intervals(start,end):
    with pytest.raises(ValueError):
        render(json.dumps([dict(start_ms=start,end_ms=end,text="Hi")]).encode(),"srt")


def test_silent_guard_does_not_authorize_seek(monkeypatch, tmp_path):
    from said.dialogue import readers
    silent = bytes(2*audiobook.RATE)
    def decode(args, limit, timeout):
        assert "-ss" not in args
        return silent + b"\x01\x00"
    monkeypatch.setattr(readers,"_bounded_output",decode)
    assert audiobook._decode(tmp_path/"example.mkv",1,"ffmpeg",240*audiobook.RATE,
                             audiobook._digest(silent)) == b"\x01\x00"


def test_inventory_excludes_cover_without_renumbering_tracks(tmp_path, monkeypatch):
    from said.dialogue import readers
    def probe(args, *rest):
        assert "stream_disposition=attached_pic" in args[args.index("-show_entries")+1]
        return json.dumps({"streams":[
            {"index":0,"codec_type":"video","disposition":{"attached_pic":1}},
            {"index":1,"codec_type":"audio"},
            {"index":2,"codec_type":"video","disposition":{"attached_pic":0}},
        ]}).encode()
    monkeypatch.setattr(readers,"_bounded_output",probe)
    tracks = readers.media_tracks(tmp_path/"example.mp4")
    assert [(r["index"],r["type"]) for r in tracks] == [(1,"audio"),(2,"video")]
