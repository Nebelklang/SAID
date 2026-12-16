"""The installed contract must describe exactly what argparse can execute."""
import copy
import importlib.abc
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

from said.agent import contract, language
from said.cli import build_parser, main


def test_real_parser_and_all_skills():
    result = contract.check()
    assert result["ok"], result
    assert result["operations"] == 81
    for action in ("preview", "benchmark"):
        row = contract.operation("drama " + action)
        assert row["command"] == "said drama " + action
        required = {o["names"][0] for o in row["options"] if o.get("required")}
        assert "--model" in required
        assert ("--text" in required) == (action == "preview")
    assert language.languages()["generation"]["scope"] == "sentence_preview"
    assert contract.operation("game wwise")["command"] == "said game wwise"
    assert contract.operation("game dash2")["command"] == "said game dash2"
    assert contract.operation("game iostore")["command"] == "said game iostore"
    assert result["skill_commands"] == sum(
        len(list(contract._commands(content))) for _, content in contract._skill_texts()
    )
    assert all(list(contract._commands(content)) for _, content in contract._skill_texts())


def test_single_operation_lookup_is_compact(capsys):
    assert main(["agent", "operations", "--command", "text brief"]) == 0
    output = capsys.readouterr().out
    operation = json.loads(output)
    assert operation["command"] == "said text brief"
    assert {"names": ["--job"], "required": True} in operation["options"]
    assert "operations" not in operation
    assert (len(output) + 3) // 4 <= 65


def test_profile_text_workflow(capsys):
    assert main(["agent", "operations", "--workflow", "profile-text"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["mode"] == "plan_only"
    steps = plan["steps"]
    assert [s["argv"][2] for s in steps] == ["find", "install", "list", "verify", "init", "brief", "check"]
    for s in steps[:2]:
        assert s["argv"][-4:] == ["--source", "{catalog}", "--sha256", "{sha256}"]
    assert all(s["check"] for s in steps)
    assert steps[-1]["argv"][-1] == "--require-complete"


def test_contract_mutation_is_detected(monkeypatch):
    frozen = copy.deepcopy(contract.load())
    frozen["operations"][0]["options"].pop()
    monkeypatch.setattr(contract, "load", lambda: frozen)
    assert not contract.check()["ok"]


def test_mirror_and_invalid_skill_command(tmp_path):
    assert contract.mirror(tmp_path)["ok"]
    assert contract.check(tmp_path)["ok"]
    source = tmp_path / ".agents/skills/said-text/SKILL.md"
    source.write_text(source.read_text(encoding="utf-8") + "\nsaid text command-that-does-not-exist\n", encoding="utf-8")
    contract.mirror(tmp_path)
    assert not contract.check(tmp_path)["ok"]


def test_language_policy_and_locale_exception():
    escaped = "\u0070\u0072\u0075\u0065\u0066\u0065\u006e"
    assert language.inspect_text("source.py", "def " + escaped + "(): pass")
    assert not language.inspect_text("text/locales/de/source.json", escaped)
    assert not language.locale_material("locales/not-a-locale/source.json")
    assert not language.inspect_text("source.py", 'print("English text")')
    assert language.inspect_text("readme.md", "\u4f60\u597d")


def test_environment_doctor_does_not_find_projects(monkeypatch, capsys):
    monkeypatch.setattr(Path, "rglob", lambda *a, **k: (_ for _ in ()).throw(AssertionError("No filesystem discovery")))
    assert main(["doctor"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["runtime_dependencies"] == [] and "path" not in result


def test_every_public_module_imports_with_audio_blocked():
    script = r'''
import importlib, importlib.abc, pkgutil, sys
blocked = {'numpy','scipy','soundfile','torch','torchaudio','librosa','onnxruntime','transformers'}
class Deny(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in blocked:
            raise RuntimeError('Blocked dependency: ' + fullname)
sys.meta_path.insert(0,Deny())
import said
for info in pkgutil.walk_packages(said.__path__, said.__name__+'.'):
    if info.name != 'said.__main__': importlib.import_module(info.name)
from said.agent.contract import check
assert check()['ok']
assert not (blocked & set(sys.modules))
try: importlib.import_module('numpy')
except RuntimeError: pass
else: raise AssertionError('The mutation blocker is inactive')
print('All shipped modules imported; dependency blocker proved active')
'''
    done = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_core_does_not_import_text_domain():
    script = "import said.core.bible, sys; assert not any(n.startswith('said.text') for n in sys.modules)"
    done = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_underscored_language_markers_are_checked():
    assert language.inspect_text("source.py", "field = 1", {"field_value"}) == []
    assert language.inspect_text("source.py", "field_value = 1", {"field_value"})


def test_inline_skill_commands_are_checked(monkeypatch):
    original = list(contract._skill_texts())
    name, content = original[0]
    monkeypatch.setattr(contract, "_skill_texts", lambda root=None: iter([(name, content + "\nUse `said text invalid-operation --job project`.\n"), *original[1:]]))
    assert not contract.check()["ok"]


def test_public_documentation_commands_are_checked(tmp_path):
    contract.mirror(tmp_path)
    (tmp_path / "README.md").write_text("Use `said text export --output localized.json`.\n", encoding="utf-8")
    assert not contract.check(tmp_path)["ok"]


def test_all_inline_public_commands_have_required_arguments():
    root = Path(__file__).resolve().parents[1]
    public = root / "release/public"
    if not public.is_dir():
        public = root
    parser = build_parser()
    for path in [public / "README.md", public / "AGENTS.md", *sorted((public / "docs").glob("*.md"))]:
        for match in re.finditer(r"`(said [^`]+)`", path.read_text(encoding="utf-8")):
            assert contract.validate_example(parser, match.group(1)), path


def test_exact_help_only_and_no_polluted_json(capsys):
    parser = build_parser(include_private=False)
    assert contract.validate_example(parser, "said text check --help")
    assert contract.validate_example(parser, "said text export -h")
    assert not contract.validate_example(parser, "said text invalid --help")
    assert not contract.validate_example(parser, "said text export --unknown --help")
    assert not contract.validate_example(parser, "said text export --help --unknown")
    assert not contract.validate_example(parser, "said text export --output demo.json")
    assert capsys.readouterr().out == ""
