"""Synthetic language records. No game files or installed speech model required."""
import struct
from pathlib import Path

import pytest

from said.game import telltale_audio, telltale_dialogue as db


def _record(key=7, text="Grüße!", animation="", voice=""):
    data = struct.pack("<II", key, key)
    for value in ("Pilot", text, animation, voice):
        raw = value.encode("cp1252")
        data += struct.pack("<II", len(raw) + 8, len(raw)) + raw
    return data + b"010" + bytes(4)


def _document(*records):
    kinds = [(b"LanguageDatabase", 0xE77FE969), (b"LanguageResource", 0x35A65A6A),
             (b"Flags", 0x7B9CB6F9)]
    header = b"NIBM" + struct.pack("<I", len(kinds))
    for name, signature in kinds:
        header += struct.pack("<I", len(name) + 6) + b"class " + name + struct.pack("<I", signature)
    payload = b"".join(records)
    return header + struct.pack("<II", len(payload) + 8, len(records)) + payload


def test_language_rows_preserve_handles_and_missing_values():
    doc = _document(_record(), _record(11, "", "turn.anm", "answer.vox"))
    assert db.probe(doc) == dict(format="langdb", version=0, count=2, rows=[
        dict(id=7, text="Grüße!", prefix="Pilot", animation="", voice=""),
        dict(id=11, text="", prefix="Pilot", animation="turn.anm", voice="answer.vox"),
    ])
    assert db.probe(b"NIBM" + bytes(256)) is None
    assert db.probe(b"6VSM") is None


@pytest.mark.parametrize("magic,version", [(0xFB4A1764, 1), (0xEB794091, 2)])
def test_legacy_wrappers(magic, version):
    doc = _document(_record(text="A" * 13000))
    try:
        packed = telltale_audio.mbin_payload(struct.pack("<I", magic) + doc[4:], encrypt=True)
    except ValueError as exc:
        if str(exc) != "telltale_codec_missing":
            raise
        pytest.skip("Optional archive codec unavailable")
    assert db.probe(packed) == {**db.probe(doc), "version": version}


@pytest.mark.parametrize("invalid", [
    _document(_record(), _record()), _document(_record(text="A\x00B")),
    _document(_record()[:-1]), _document(_record() + b"x"),
    _document(_record()[:4] + bytes(4) + _record()[8:]),
    _document(_record()[:8] + bytes(4) + _record()[12:]),
    _document(_record()[:-7] + b"???" + bytes(4)),
    _document(_record()[:-1] + b"X"),
    _document(_record()).replace(b"Pilot", b"Pil\x81t"),
    _document(_record())[:-5], _document(_record()) + b"x",
    _document()[:-4] + b"\xff" * 4,
])
def test_invalid_whole_document_rejected(invalid):
    with pytest.raises(ValueError, match="invalid_telltale_dialogue"):
        db.probe(invalid)


def test_archive_keeps_languages_separate(monkeypatch):
    docs = {"loc/a.langdb": _document(_record()), "b.LANGDB": _document(_record(text="Hello"))}
    entries = [dict(name=name, size=len(value)) for name, value in docs.items()]
    entries.append(dict(name="7.vox", size=8))
    monkeypatch.setattr(telltale_audio, "archive_index", lambda p: entries)
    monkeypatch.setattr(telltale_audio, "read_entry", lambda p, m: docs[m["name"]])
    path = Path("sample.ttarch")
    assert [(name, d["rows"][0]["text"]) for name, d in db.archive_dialogue(path)] == [
        ("a.langdb", "Grüße!"), ("b.LANGDB", "Hello")]
    entries[0]["size"] = 5 << 20
    with pytest.raises(ValueError):
        list(db.archive_dialogue(path))
