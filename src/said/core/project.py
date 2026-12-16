"""Portable project references and localization locale normalization."""
from __future__ import annotations

import re
from pathlib import Path

from .provenance import hash_file


def canonical_locale(locale: str) -> str:
    normalized = locale.strip().replace("_", "-")
    if not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", normalized):
        raise ValueError(f"Invalid locale: {locale}")
    parts = normalized.split("-")
    return "-".join([parts[0].lower(), *[
        part.title() if len(part) == 4 and part.isalpha() else
        part.upper() if len(part) == 2 and part.isalpha() else part.lower()
        for part in parts[1:]
    ]])


def file_reference(path: str | Path) -> dict:
    path = Path(path).resolve()
    return {"path": str(path), "sha256": hash_file(path)}


def reference_matches(reference: dict) -> bool:
    try:
        return hash_file(reference["path"]) == reference["sha256"]
    except OSError:
        return False
