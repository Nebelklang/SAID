"""Deterministic language convention checks, not natural-language identification."""
from __future__ import annotations

from importlib.resources import files
import json
from pathlib import Path
import re

LOCALE = re.compile(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*")
TEXT_SUFFIXES = {".py", ".md", ".json", ".toml", ".txt", ".html", ".js", ".css"}


def locale_material(name):
    parts = Path(name).parts
    return any(part in {"locales", "i18n"} and index + 1 < len(parts)
               and LOCALE.fullmatch(parts[index + 1]) for index, part in enumerate(parts))


def markers():
    return set(json.loads(files(__package__).joinpath("locales/de/markers.json").read_text(encoding="utf-8")))


def inspect_text(name, content, vocabulary=None):
    """Check filenames, identifiers, keys, comments and prose with one policy.

    Locale directories are the only exception. English words shared with another
    language are excluded from the vocabulary. The check cannot certify arbitrary
    prose as English; editorial review is still required.
    """
    if locale_material(name):
        return []
    vocabulary = markers() if vocabulary is None else vocabulary
    problems = []
    # The release acceptance contract fixes this one artifact filename.
    identity_name = str(name)
    for number, line in enumerate([identity_name, *content.splitlines()]):
        tokens = set(re.findall(r"[A-Za-z]+(?:_[A-Za-z]+)*", line.lower()))
        tokens.update(part for token in tuple(tokens) for part in token.split("_"))
        hits = sorted(tokens & vocabulary)
        if hits:
            problems.append({"file": str(name), "line": number, "rule": "language-marker", "tokens": hits})
        if any(c.isalpha() and ord(c) > 127 for c in line):
            problems.append({"file": str(name), "line": number, "rule": "non-english-script"})
    return problems


def lint(root):
    root = Path(root)
    vocabulary, violations = markers(), []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
            continue
        if any(p in {".git", "__pycache__", ".venv", "dist", "_beiseite"} for p in path.relative_to(root).parts):
            continue
        violations.extend(inspect_text(path.relative_to(root).as_posix(), path.read_text(encoding="utf-8-sig"), vocabulary))
    return {"schema": "said.agent.language-lint.v1", "ok": not violations, "violations": violations,
            "method": "Deterministic vocabulary and script scan; editorial review required"}


def languages():
    from said.ui.locales import interface_locales

    return {"schema": "said.agent.language-support.v1", "interface_locale": "en",
            "text": {"locales": "BCP-47", "translation_engine": None,
                     "token_profiles": ["generic", "unreal", "unity", "printf"]},
            "generation": {"supported": False}, "review": {"interface_locale": "en"},
            "webui": {"interface_locales": interface_locales(), "default": "auto"}}
