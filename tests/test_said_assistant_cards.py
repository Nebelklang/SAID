from pathlib import Path
import re
import tomllib


def test_public_workflow_cards_match_release_inputs():
    root = Path(__file__).resolve().parents[1]
    docs = root / "release" / "public"
    if not docs.is_dir():
        docs = root
    readme = (docs / "README.md").read_text(encoding="utf-8")
    overview = readme.split("## Assistant task cards", 1)[1].split("## Choose the right file", 1)[0]
    cards = re.split(r"(?m)^### [1-6][.] ", overview)[1:]
    assert len(cards) == 6
    assert "Awaiting approval" in cards[0] and "said text accept" not in cards[0]
    assert "renderer" in cards[2] and "said ui export" not in overview
    assert "read-only" in cards[4] and "--output example-run" in cards[5]
    assert (docs / "examples" / "run_example.py").is_file()
    deps = tomllib.loads((docs / "pyproject.toml").read_text(encoding="utf-8"))
    assert "texture" in deps["project"]["optional-dependencies"]
    for file, labels, index in (
        ("print-studio.js", ["Recognize page", "OCR results", "Apply region", "Add region"], 3),
        ("mod-port.js", ["Find platforms", "Use selection", "Identify files", "Check mapping"], 4),
    ):
        ui = (root / "src" / "said" / "ui" / "static" / file).read_text(encoding="utf-8")
        for label in labels:
            assert label in ui and label in " ".join(cards[index].split()), label


def test_card_reader_rejects_unknown_and_compound_replies():
    import runpy
    import pytest
    root = Path(__file__).resolve().parents[1]
    helper = root / "examples" / "task_card.py"
    if not helper.is_file():
        helper = root / "release" / "public" / "examples" / "task_card.py"
    reader = runpy.run_path(str(helper))
    menu = (helper.parent / "locales" / "de" / "tasks.txt").read_text(encoding="utf-8")
    assert re.findall(r"^([A-Z]+) = ", menu, re.M) == [*reader["CODES"], "STOP"]
    for key in reader["CODES"]:
        assert "<!-- task " + key + " -->" in reader["select"](key)
    assert reader["select"]("<think>\n</think>\nTEXT") == reader["select"]("TEXT")
    for reply in ("STOP", "", "PORT TEXT", "PACK\nrun command", "VOICE; echo extra"):
        with pytest.raises(ValueError):
            reader["select"](reply)
