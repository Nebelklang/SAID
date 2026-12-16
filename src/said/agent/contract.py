"""Check a frozen operation contract against argparse and canonical skills."""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from importlib.resources import files
import io
import json
from pathlib import Path
import re
import shlex

SKILLS = ("said-start", "said-text", "said-bible", "said-review", "said-diagnose", "said-game-map",
          "said-models", "said-speech", "said-media", "said-print", "said-projects", "said-api")


def load():
    from said.ui.locales import interface_language_options

    contract = json.loads(files(__package__).joinpath("contract.json").read_text(encoding="utf-8"))
    for operation in contract["operations"]:
        for option in operation["options"]:
            choices_from = option.pop("choices_from", None)
            if choices_from == "ui_locales":
                option["choices"] = list(interface_language_options())
            elif choices_from == "pack_kinds":
                from said.core.pack_catalog import SELECT_KINDS

                option["choices"] = list(SELECT_KINDS)
    return contract


def operation(name):
    command = name if name.startswith("said ") else "said " + name
    for row in load()["operations"]:
        if row["command"] == command:
            return {"command": command, "options": [
                {"names": option["names"], **{key: option[key] for key in ("required", "choices", "nargs") if option[key]}}
                for option in row["options"] if option["names"] != ["-h", "--help"]
            ]}
    raise ValueError("Unknown operation: " + name)


def parser_operations(parser):
    operations = []

    def visit(current, command):
        children = [a for a in current._actions if isinstance(a, argparse._SubParsersAction)]
        if children:
            for name, child in children[0].choices.items():
                visit(child, command + [name])
        else:
            operations.append({"command": " ".join(["said", *command]),
                               "options": [{"names": a.option_strings, "required": a.required,
                                            "choices": list(a.choices) if a.choices is not None else None,
                                            "nargs": a.nargs} for a in current._actions if a.option_strings]})
    visit(parser, [])
    return operations


def _skill_texts(root=None):
    for name in SKILLS:
        if root is not None:
            path = Path(root) / ".agents/skills" / name / "SKILL.md"
            yield name, path.read_text(encoding="utf-8")
        else:
            yield name, files(__package__).joinpath("skills", name, "SKILL.md").read_text(encoding="utf-8")


def _commands(content):
    """Full-line examples and inline invocations with explicit options.

    A bare subcommand mentioned in prose is a reference, not a runnable example.
    """
    for line in content.splitlines():
        full = re.fullmatch(r"\s*said ([^`]+)", line)
        if full:
            yield "said " + full.group(1).strip()
        else:
            for inline in re.finditer(r"`(said [^`]+)`", line):
                if "--" in inline.group(1):
                    yield inline.group(1)


def _documentation_texts(root):
    public = Path(root) / "release/public"
    if not public.is_dir():
        public = Path(root)
    paths = [public / "README.md", public / "AGENTS.md", *sorted((public / "docs").glob("*.md"))]
    for path in paths:
        if path.is_file():
            yield path.relative_to(public).as_posix(), path.read_text(encoding="utf-8")


def validate_example(parser, command):
    """Check a complete invocation or the exact help command of a declared operation."""
    args = shlex.split(command)
    if not args or args[0] != "said" or len(args) == 1:
        return False
    if any(v in {"-h", "--help"} for v in args):
        if args[-1] not in {"-h", "--help"} or not any(
            row["command"].split() == args[:-1] for row in parser_operations(parser)
        ):
            return False
    with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
        try:
            parser.parse_args(args[1:])
        except SystemExit as exc:
            return exc.code == 0 and args[-1] in {"-h", "--help"}
    return True


def check(root=None):
    from said.cli import build_parser
    parser = build_parser(include_private=False)
    actual, expected = parser_operations(parser), load()
    problems = []
    if expected.get("schema") != "said.agent.contract.v1" or expected.get("operations") != actual:
        problems.append("Operation contract differs from the actual parser")
    commands, documentation_commands = 0, 0

    def validate(command, source):
        try:
            if validate_example(parser, command):
                return True
        except ValueError:
            pass
        problems.append("Invalid documented command: " + source)
        return False

    for workflow, plan in expected.get("workflows", {}).items():
        for step in plan["steps"]:
            validate(shlex.join(step["argv"]), workflow)

    try:
        for name, content in _skill_texts(root):
            for command in _commands(content):
                if validate(command, name):
                    commands += 1
            if root:
                folders = [Path(root) / ".claude/skills"]
                if (Path(root) / "src/said/agent").is_dir():
                    folders.append(Path(root) / "src/said/agent/skills")
                for folder in folders:
                    mirror_path = folder / name / "SKILL.md"
                    if not mirror_path.is_file() or mirror_path.read_text(encoding="utf-8") != content:
                        problems.append("Skill mirror differs: " + name)
        if root is not None:
            for name, content in _documentation_texts(root):
                for command in _commands(content):
                    if validate(command, name):
                        documentation_commands += 1
    except (OSError, ValueError) as exc:
        problems.append("Skill resource missing or invalid: " + type(exc).__name__)
    return {"schema": "said.agent.contract-check.v1", "ok": not problems,
            "operations": len(actual), "skill_commands": commands,
            "documentation_commands": documentation_commands, "problems": problems}


def mirror(root):
    """The repository source is canonical; installed copies can seed a new root."""
    root = Path(root)
    source = root / ".agents/skills"
    texts = dict(_skill_texts(root)) if all((source / name / "SKILL.md").is_file() for name in SKILLS) else dict(_skill_texts())
    written = []
    targets = [source, root / ".claude/skills"]
    package = root / "src/said/agent"
    if package.is_dir():
        targets.append(package / "skills")
    for folder in targets:
        for name, content in texts.items():
            path = folder / name / "SKILL.md"
            if path.exists() and path.read_text(encoding="utf-8") == content:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            written.append(path.relative_to(root).as_posix())
    return {"schema": "said.agent.skill-mirror.v1", "ok": True, "written": written}
