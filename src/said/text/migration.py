"""Read historical text receipts and explicitly migrate them without losing originals."""
from __future__ import annotations

import json
from pathlib import Path

from said.core.jobs import atomic_new, project_lock, read_json, write_receipt
from said.core.provenance import hash_file

_VOCABULARY = json.loads((Path(__file__).parent / "locales" / "de" / "legacy.json").read_text(encoding="utf-8"))
PATHS = {"config": "text-job.json", "inventory": "inventory/receipt.json",
         "questions": "questions/questions.json", "answers": "answers.json",
         "translations": "translations/translations.json", "rejected": "translations/rejected.json",
         "export": "export/receipt.json"}
SCHEMAS = {"config": "said.text.job.v1", "inventory": "said.text.inventory.v1",
           "questions": "said.text.questions.v1", "answers": "said.text.answers.v1",
           "translations": "said.text.translations.v1", "rejected": "said.text.rejected.v1",
           "export": "said.text.export.v1"}
RECEIPT_PATHS = frozenset(PATHS.values()) | frozenset(_VOCABULARY["paths"].values())


def _convert(value, parent=None):
    if isinstance(value, list):
        return [_convert(item, parent) for item in value]
    if isinstance(value, dict):
        # These dictionaries are indexed by user IDs or literal protected tokens.
        preserve = parent in {"translations", "checks", "accepted", "rejected"} or (
            parent in {"source", "target"} and all(isinstance(item, int) for item in value.values()))
        return {(key if preserve else _VOCABULARY["keys"].get(key, key)):
                _convert(item, key if preserve else _VOCABULARY["keys"].get(key, key))
                for key, item in value.items()}
    if isinstance(value, str):
        if parent == "schema":
            return _VOCABULARY["schemas"].get(value, value)
        if parent in {"kind", "suggested_scope"}:
            return _VOCABULARY["values"].get(value, value)
    return value


def is_legacy(job) -> bool:
    value = read_json(Path(job) / PATHS["config"], {})
    return value.get("schema") in _VOCABULARY["schemas"]


def receipt_paths(job):
    """Select the authoritative receipt paths from the published config."""
    return _VOCABULARY["paths"] if is_legacy(job) else PATHS


def read_state(job, section):
    """Reading a legacy job does not create, rename, or modify any of its receipts."""
    if section not in PATHS:
        raise ValueError(f"Unknown text state section: {section}")
    job = Path(job)
    paths = receipt_paths(job)
    value = read_json(job / paths[section], {})
    if paths is not PATHS:
        value = _convert(value)
        if value:
            value["schema"] = SCHEMAS[section]
    return value


def migrate_job(job):
    """Publish the new config last; originals are preserved with verified hashes.

    Reentry after an interrupted migration reuses byte-identical backups. A
    different existing new receipt is an error, never an implicit overwrite.
    """
    job = Path(job)
    with project_lock(job, "text-migrate"):
        if not is_legacy(job):
            config = read_json(job / PATHS["config"], {})
            if config.get("schema") != SCHEMAS["config"]:
                raise ValueError("Invalid text job")
            return {"status": "unchanged", "schema": SCHEMAS["config"]}
        states = {section: read_state(job, section) for section in PATHS}
        preserved = []
        for section, relative in _VOCABULARY["paths"].items():
            source = job / relative
            if not source.is_file():
                continue
            destination = job / "migration" / "original" / relative
            digest = hash_file(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                if hash_file(destination) != digest:
                    raise ValueError(f"Migration backup differs: {destination}")
            else:
                payload = source.read_bytes()
                atomic_new(destination, lambda path, payload=payload: path.write_bytes(payload))
            if hash_file(destination) != digest:
                raise ValueError(f"Migration backup verification failed: {destination}")
            preserved.append({"path": relative, "backup": str(destination.relative_to(job)), "sha256": digest})
        for section in [name for name in PATHS if name != "config"]:
            if not states[section]:
                continue
            destination = job / PATHS[section]
            existing = read_json(destination)
            comparable = dict(existing) if isinstance(existing, dict) else existing
            if isinstance(comparable, dict) and "written_at" not in states[section]:
                comparable.pop("written_at", None)
            if existing is not None and comparable != states[section]:
                raise ValueError(f"Migration destination differs: {destination}")
            write_receipt(destination, states[section])
        write_receipt(job / "migration" / "receipt.json",
                      {"schema": "said.text.migration.v1", "preserved": preserved,
                       "target_schema": SCHEMAS["config"]})
        # Replace rather than merge: old vocabulary must not survive in new config.
        config_path = job / PATHS["config"]
        import os
        import uuid
        temporary = config_path.with_name(f".{config_path.name}.{uuid.uuid4().hex}.part")
        try:
            write_receipt(temporary, states["config"])
            os.replace(temporary, config_path)
        finally:
            temporary.unlink(missing_ok=True)
        return {"status": "migrated", "schema": SCHEMAS["config"], "preserved": preserved}
