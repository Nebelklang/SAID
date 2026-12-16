import json
import pytest
from said.text.timed_sidecar import render
from said.dialogue.subtitles import parse_cues
from said.ui import audiobook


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
