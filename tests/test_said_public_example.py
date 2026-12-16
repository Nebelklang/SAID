"""Run the documented example through fresh CLI processes with imports blocked."""
import json
from pathlib import Path
import subprocess
import sys

import pytest


def example_directory():
    root = Path(__file__).resolve().parents[1]
    return root / ("examples" if (root / "examples/run_example.py").is_file() else "release/public/examples")


def test_documented_example(tmp_path):
    examples = example_directory()
    output = tmp_path / "example"
    done = subprocess.run([sys.executable, "-B", str(examples / "run_example.py"), "--output", str(output)],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    result = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert result["audio_libraries_blocked"]
    assert set(result["formats"]) == {"json", "locres"}
    assert all(r["decision_revision"] == 2 and r["fresh_process_resume"] and r["roundtrip"] for r in result["formats"].values())


@pytest.mark.parametrize("ambiguous,budget", [(False, 1350), (True, 1450)])
def test_cli_briefing_stays_within_fixed_context_budget(tmp_path, ambiguous, budget):
    examples = example_directory() / "crossmedia"
    source = examples / "source.json"
    reference = []
    if ambiguous:
        original = json.loads(source.read_text(encoding="utf-8"))
        source = tmp_path / "source.json"
        source.write_text(json.dumps({**original, "harbour/shadow": original["harbour/greeting"]}), encoding="utf-8")
        translation = tmp_path / "reference.json"
        translation.write_text(json.dumps({**original, "harbour/shadow": "The beacon waits."}), encoding="utf-8")
        reference = ["--reference", translation]
    job = tmp_path / "job"

    def cli(*args):
        run = subprocess.run([sys.executable, "-B", "-m", "said", *map(str, args)],
                             capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert run.returncode == 0, run.stderr or run.stdout
        return json.loads(run.stdout), run.stdout.rstrip("\n")

    cli("text", "init", "--job", job, "--source", source, "--format", "json",
        "--source-language", "en-US", "--target-language", "en-GB", *reference)
    cli("bible", "import", "--job", job, "--file", examples / "bible.json")
    compact, wire = cli("text", "brief", "--job", job)
    full, _ = cli("text", "brief", "--job", job, "--full")
    # Match the independent audit's dependency-free token estimate.
    assert (len(wire) + 3) // 4 <= budget
    assert compact["schema"] == "said.text.briefing.compact.v1"
    assert full["schema"] == "said.text.briefing.v1"
    assert compact["bible"]["revision"] == full["entries"][0]["context"]["bible"]["revision"]
    evidence = compact["evidence"]
    for short, original in zip(compact["entries"], full["entries"], strict=True):
        assert short["id"] == original["id"] and short["source"] == original["source"]
        assert "hint" not in short and "masked" not in short
        for field in ("entries", "later_knowledge"):
            assert [evidence[key] for key in short["bible"].get(field, [])] == original["context"]["bible"][field]
    if ambiguous:
        question = compact["questions"][0]
        assert question["bible_context"].keys() == set(question["ids"])
        zero, _ = cli("text", "brief", "--job", job, "--limit", 0)
        assert zero["entries"] == [] and zero["questions"] == compact["questions"]
        later, _ = cli("text", "brief", "--job", job, "--question-limit", 1, "--question-offset", 1)
        assert later["questions"] == [] and later["question_page"] == {"offset": 1, "total": 1}
