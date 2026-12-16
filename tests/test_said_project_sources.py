"""The SDK can use an optional project reader through the public CLI."""
import json

import pytest

from said.cli import main
from said.project import sources


def _reader(name, suffix=".demo", **updates):
    def read(path, context):
        assert context.read_bytes() == b"project"
        media = context.reference("speech.wav")
        return {"media": [media, media], "tracks": [{"name": "Dialogue", "items": 2}]}

    class Point:
        def load(self):
            return {"id": name, "suffixes": [suffix], "read": read, **updates}

    return Point()


def test_reader_installation_is_optional(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sources, "entry_points", lambda group: [])
    assert sources.listing() == []
    assert main(["project", "sources", str(tmp_path / "example.demo")]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["message"] == "No project source readers installed"


def test_project_source_summary_through_cli(monkeypatch, capsys, tmp_path):
    def points(*, group):
        assert group == "said.project_sources"
        return [_reader("demo", ".DEMO")]

    monkeypatch.setattr(sources, "entry_points", points)
    project = tmp_path / "example.demo"
    project.write_bytes(b"project")
    assert sources.listing() == [{"id": "demo", "title": "demo", "suffixes": [".demo"], "builtin": False}]
    assert main(["project", "sources", str(project), "--summary"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["schema"] == sources.SUMMARY_SCHEMA
    assert report["counts"]["media"] == 2
    assert report["files"] == [{"path_name": "speech.wav", "role": "audio", "exists": False, "uses": 2}]
    assert str(tmp_path) not in json.dumps(report)


def test_overlapping_extensions_require_explicit_reader(monkeypatch, tmp_path):
    monkeypatch.setattr(sources, "entry_points", lambda group: [_reader("two"), _reader("one")])
    project = tmp_path / "example.demo"
    project.write_bytes(b"project")
    with pytest.raises(ValueError, match="Use --reader with one of: one, two"):
        sources.inventory(project)
    assert sources.inventory(project, reader="two")["project"]["kind"] == "two"


def test_missing_reader_implementation_has_cli_error(monkeypatch, capsys, tmp_path):
    entry = _reader("broken", read=None, implementation="nonexistent_project_reader")
    monkeypatch.setattr(sources, "entry_points", lambda group: [entry, _reader("working", ".good")])
    project = tmp_path / "example.demo"
    project.write_bytes(b"project")
    assert main(["project", "sources", str(project)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["error"]["message"] == "Project source reader 'broken' cannot be loaded (ModuleNotFoundError)"
    usable = tmp_path / "example.good"
    usable.write_bytes(b"project")
    assert sources.inventory(usable)["project"]["kind"] == "working"
