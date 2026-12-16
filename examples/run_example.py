"""Self-authored cross-media text localization with fresh-process resume."""
from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
import subprocess
import sys

from audio_free import activate

activate()
from said.text.locres import LocresFile, LocresVersion

HERE = Path(__file__).resolve().parent


def run(output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    source_text = json.loads((HERE / "crossmedia/source.json").read_text(encoding="utf-8"))
    receipts, transcript = {}, []

    def command(*args):
        argv = [sys.executable, "-B", str(HERE / "audio_free.py"), *map(str, args)]
        completed = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", timeout=60)
        transcript.append({"command": list(map(str, args)), "exit_code": completed.returncode,
                           "stdout": completed.stdout, "stderr": completed.stderr})
        if completed.returncode:
            raise RuntimeError(completed.stdout + completed.stderr)
        return json.loads(completed.stdout)

    for fmt in ("json", "locres"):
        source = output / ("source." + fmt)
        if fmt == "json":
            source.write_text(json.dumps(source_text, indent=2) + "\n", encoding="utf-8")
        else:
            document = LocresFile(version=LocresVersion.OPTIMIZED)
            for identifier, text in source_text.items():
                namespace, _, key = identifier.rpartition("/")
                document.add_entry(namespace, key, text)
            document.save(source, backup=False)
        original = source.read_bytes()
        job = output / (fmt + "-job")
        command("text", "init", "--job", job, "--source", source, "--format", fmt,
                "--source-language", "en-US", "--target-language", "en-GB")
        command("bible", "import", "--job", job, "--file", HERE / "crossmedia/bible.json")
        brief = command("text", "brief", "--job", job)
        assert brief["bible"]["query"]["work"]
        later = {ref for row in brief["entries"] for ref in row["bible"].get("later_knowledge", [])}
        assert later and later <= brief["evidence"].keys()
        decision = {"id": "beacon-wording", "kind": "localization_decision", "revision": 1,
                    "status": "confirmed", "source": {"ref": "invented-editorial-guide", "revision": "1"},
                    "scope": {"units": ["harbour/greeting"]},
                    "check": {"kind": "exact", "value": "The beacon is ready."}}
        decision_file = output / (fmt + "-decision.json")
        decision_file.write_text(json.dumps(decision), encoding="utf-8")
        command("bible", "decide", "--job", job, "--file", decision_file, "--by", "editor")
        supplied = output / (fmt + "-supplied.json")
        supplied.write_text(json.dumps(source_text), encoding="utf-8")
        command("text", "accept", "--job", job, "--file", supplied, "--by", "editor")
        command("text", "brief", "--job", job)
        decision.update(revision=2, check={"kind": "exact", "value": "The beacon stands ready."})
        decision_file.write_text(json.dumps(decision), encoding="utf-8")
        command("bible", "decide", "--job", job, "--file", decision_file, "--by", "editor")
        review = command("bible", "review", "--job", job)
        assert next(row for row in review["units"] if row["unit"] == "harbour/greeting")["status"] == "affected"
        command("bible", "apply", "--job", job, "--ids", "harbour/greeting", "--by", "editor")
        assert command("text", "check", "--job", job)["ok"]
        exported = output / ("localized." + fmt)
        command("text", "export", "--job", job, "--output", exported)
        reopened = output / (fmt + "-reopened")
        command("text", "init", "--job", reopened, "--source", exported, "--format", fmt,
                "--source-language", "en-GB", "--target-language", "en-GB")
        loaded = command("text", "brief", "--job", reopened)
        assert next(row for row in loaded["entries"] if row["id"] == "harbour/greeting")["source"] == "The beacon stands ready."
        status = command("text", "status", "--job", job)
        assert status["translated"] == 3
        assert source.read_bytes() == original
        receipts[fmt] = {"entries": 3, "source_unchanged": True, "context_visible": True,
                         "decision_revision": 2, "roundtrip": True, "fresh_process_resume": True}
    try:
        importlib.import_module("numpy")
    except RuntimeError:
        pass
    else:
        raise AssertionError("Dependency blocker is inactive")
    result = {"audio_libraries_blocked": True, "formats": receipts}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (output / "commands.json").write_text(json.dumps(transcript, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    run(parser.parse_args().output)
