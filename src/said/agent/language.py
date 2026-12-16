"""Deterministic language convention checks, not natural-language identification."""
from __future__ import annotations

from importlib.resources import files
import hashlib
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


# These exact upstream credits, compiler examples and format strings must
# survive redistribution. Changed content needs a fresh editorial review.
_NATIVE_TEXT = {
    "CMakeLists.txt": "6126ea44483df59020b499e74ad169eb0c31614b3aba79d58296d5f108513457",
    "NOTICE": "1bf4213bf80f54bfaa636e5f3f8bd62060f6dc32f299ce3d211894d12560ff5a",
    "external/libyaml/License": "c40112449f254b9753045925248313e9270efa36d226b22d82d4cc6c43c57f29",
    "licenses/FISH-AUDIO-COMMUNITY-LICENSE-1.0.md": "733a32442087acbda12ecafe8e71eb8ee5890c89b50ce7ac4ea3777faa3c823e",
    "src/community_models/fish_drama3/generator.cpp.patch": "028bcce40da6c184df6a1b914d4439f77c02d5a0fcf6eb94847c925a4b4139e3",
    "include/engine/framework/core/backend_weight_store.h.patch": "3486ee3692c7790f141becc08c0947ad6610c80e099fba0b0201d087d4e522fe",
    "external/ggml/src/ggml-cuda/ggml-cuda.cu.patch": "e84ac0ceb5591e40d216d4bbbda411d34cc4a221e0c12f51f135912362a528be",
}


def inspect_text(name, content, vocabulary=None):
    """Check filenames, identifiers, keys, comments and prose with one policy.

    Check reviewed native material by digest. English words shared with another
    language are excluded from the vocabulary. The check cannot certify arbitrary
    prose as English; editorial review is still required.
    """
    if locale_material(name):
        return []
    path = str(name).replace(chr(92), "/")
    if path.startswith("src/said/native/engine/"):
        expected = _NATIVE_TEXT.get(path.removeprefix("src/said/native/engine/"))
        if expected and hashlib.sha256(content.replace("\r\n", "\n").encode()).hexdigest() == expected:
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
            "generation": {"supported": True, "scope": "sentence_preview", "model": "drama3",
                           "requires": ["compatible_model", "native_runtime"], "review_required": True},
            "review": {"interface_locale": "en"},
            "webui": {"interface_locales": interface_locales(), "default": "auto"}}
