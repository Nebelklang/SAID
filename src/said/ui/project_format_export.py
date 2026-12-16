"""Authenticated POST extension for BrowserProjects. Never register as GET."""
import hashlib
import json
import os
from pathlib import Path
import re
from threading import Lock

from said.core import bible
from said.review.files import _identity, read_stable_bytes
from said.text import format_export as adapter, job, subtitle_export
from . import progress, project_external, project_storage
from .disc_session import confirm_folder

_PICKER = Lock()
_HASH = re.compile(r"[0-9a-f]{64}")


def _require(condition):
    if not condition:
        raise ValueError("Format export unavailable")


def _registered(server, ws):
    projects = server.browser_projects
    return (not server.retiring.is_set() and projects is not None and not projects.read_only
            and server.disc and server.disc.picker and ws.kind == "project" and not ws.read_only
            and not ws.review and ws.start and server.workspaces.get(ws.id) is ws
            and projects.workspaces.get(ws.id) is ws and ws.root.parent.parent in getattr(projects, "library_roots", (projects.root,)))


def _original(server, ws):
    _require(_registered(server, ws))
    with server.browser_projects.lock:
        # Same directory and workspace identity checks as the storage panel.
        path = project_storage._folders(server, ws).get("original")
        _require(path is not None)
        return path, server.browser_projects.originals[ws.root.parent][1]


class _PairConflict(ValueError):
    """Fixed public codes only. Do not expose paths, keys or source strings."""


def _json_option(item, origin, config, number):
    locale = config["target_locale"]
    reference = item.get("reference")
    saved = config.get("reference")
    if (origin.get("reference_locale") != locale or type(origin.get("matches")) is not int
            or origin["matches"] < 1 or not isinstance(reference, dict) or reference.get("format") != "json"
            or not isinstance(saved, dict) or saved.get("format") != "json"):
        return None
    for binding in (item, reference, saved):
        digest = binding.get("sha256")
        if not isinstance(digest, str) or not _HASH.fullmatch(digest):
            return None
    return {"part": number, "format": "json", "reference": "json"}


def _selection(options, data):
    item, = [v for v in options["items"] if v["part"] == data["part"]]
    selected = data.get("reference", False)
    _require(not selected or "reference" in item)
    if item["format"] == "json":
        _require(selected is True and item.get("reference") == "json")
    return item


def _check_json_pair(origin, raw, target, locale):
    _require(adapter._sha(raw) == origin["sha256"] and adapter._sha(target) == origin["reference"]["sha256"])
    for issue in adapter.review_pair(raw, target, "json", target_locale=locale):
        if not issue.copy_only:
            code = {"keys": "jsonKeys", "unsafe_key": "jsonKeys", "duplicate": "jsonKeys",
                    "language": "jsonLanguage"}.get(issue.code, "jsonTemplate")
            raise _PairConflict(code)


def _json_download(ws, origin, rows, record, config, prefix, raw, target, texts):
    locale = config["target_locale"]
    _check_json_pair(origin, raw, target, locale)
    layout, path, saved = adapter._bound_catalog(ws.root, target, origin, rows, record, config, prefix)
    payload = adapter._render(raw, "json", rows, texts, locale, json_layout=layout)
    _require(read_stable_bytes(adapter._path(path), limit=8 << 20) == saved)
    return payload


def _snapshot(ws, version):
    root = ws.root
    adapter._path(root, directory=True)
    config = job._config(root)
    source = adapter._path(root.parent / "source.json")
    _require(config["source"]["format"] == "json" and Path(config["source"]["path"]) == source)
    receipt = read_stable_bytes(adapter._path(root.parent / "start.json"), limit=1 << 20)
    record = json.loads(receipt.decode("utf-8-sig"), object_pairs_hook=adapter._unique)
    locale = config["target_locale"]
    _require(root.name == "job-" + locale and locale in record.get("targets", [record["target"]]))
    origin = record["external"]
    collection = origin["format"] == "collection"
    if collection:
        _require(isinstance(origin["parts"], list) and 1 <= len(origin["parts"]) <= 16)
    numbers = range(1, len(origin["parts"]) + 1) if collection else (None,)
    options = []
    for number in numbers:
        item, _ = adapter._select(record, number)
        if item["format"] == "json":
            option = _json_option(item, origin, config, number)
            if option:
                options.append(option)
            continue
        if "xliff_workflow" in item and item["xliff_workflow"].get("target") != locale:
            continue
        if "xliff_inline" in item and item["xliff_inline"].get("target_locale") != locale:
            continue
        if (item["format"] in adapter.formats.FORMATS or item["format"] in subtitle_export.FORMATS or
                (item["format"] == "fcproj" and not collection and item.get("reference_locale") == locale)):
            _require(_HASH.fullmatch(item["sha256"]))
            option = {"part": number, "format": item["format"]}
            reference = item.get("reference")
            if (origin.get("reference_locale") == locale and isinstance(reference, dict)
                    and ((item["format"] in subtitle_export.FORMATS and reference.get("format") in subtitle_export.FORMATS)
                         or item["format"] == reference.get("format") == "resx")
                    and _HASH.fullmatch(reference.get("sha256", ""))):
                option["reference"] = reference["format"]
            options.append(option)
    _require(options)
    state, payload, extension = progress.read_text_export(ws, version)
    _require(state == "fresh" and extension == "json" and payload)
    revision = job.export_revision(root)
    binding = [ws.id, version, revision, locale, adapter._sha(receipt)]
    stamp = hashlib.sha256(json.dumps(binding).encode()).hexdigest()
    return record, config, revision, {"stamp": stamp, "items": options}


def _template(folder, origin):
    # A recorded name is only a relative selector under the re-confirmed root.
    # Reject aliases and traversal before inspecting a single child.
    parts = origin["source"].split("/")
    _require(1 <= len(parts) <= 6)
    for name in parts:
        _require(name and name.isprintable() and name == name.strip() and not name.startswith(".")
                 and not name.endswith(".") and "\\" not in name and ":" not in name
                 and name.casefold() not in {"verborgen", "_key", "node_modules", "__pycache__", "venv", "bin", "obj"})
    path = folder.joinpath(*parts)
    _require(path.is_relative_to(folder) and path.suffix.lower() == "." + origin["format"])
    adapter._path(path)
    project_storage._directory(path.parent)
    meta = path.lstat()
    _require(meta.st_nlink == 1 and not getattr(meta, "st_file_attributes", 0) & 0x1406)
    item = path, _identity(meta)
    return item, project_external._bytes(item)


def _current(server, ws, original):
    folder, pin = _original(server, ws)
    _require(folder == original[0] and os.path.samestat(pin, original[1]))


def _download(server, ws, original, data):
    version = data["version"]
    part = data["part"]
    with job.project_lock(ws.root, "format-download", write_status=False, thread_wait=2.0):
        _current(server, ws, original)
        record, config, revision, options = _snapshot(ws, version)
        _require(options["stamp"] == data["stamp"])
        origin, prefix = adapter._select(record, part)
        fmt = origin["format"]
        option = _selection(options, data)
        _require(option["format"] == fmt)
        use_reference = data.get("reference", False)
        reference_item = None
        item, raw = _template(original[0], origin)
        source = adapter._path(ws.root.parent / "source.json")
        normalized = read_stable_bytes(source, limit=8 << 20)
        _require(adapter._sha(normalized) == config["source"]["sha256"])
        if use_reference:
            reference_item, ref_bytes = _template(original[0], origin["reference"])
            if fmt == "json":
                _require(item[0] != reference_item[0])
        if use_reference and fmt in subtitle_export.FORMATS:
            payload = subtitle_export.render_reviewed(
                ws.root, raw, expected_revision=revision, part=part, reference_template=ref_bytes)
            fmt = option["reference"]
        else:
            accepted = adapter._validated(ws.root, job, bible, normalized, revision)
            if fmt == "fcproj":
                from .dubforge_import import export_notes
                payload = export_notes(original[0], raw, origin, normalized, accepted, config["target_locale"])
            elif fmt in subtitle_export.FORMATS:
                payload = subtitle_export.render(raw, origin, normalized, accepted, prefix=prefix)
            else:
                rows = adapter._bind(origin, prefix, raw, normalized)
                texts = {row["id"]: accepted[prefix + row["id"]] for row in rows}
                if fmt == "json":
                    payload = _json_download(ws, origin, rows, record, config, prefix, raw, ref_bytes, texts)
                else:
                    layout = None
                    if use_reference:
                        layout, ref_path, ref_data = adapter._bound_resx(
                            ws.root, ref_bytes, origin, rows, record, config, prefix)
                    payload = adapter._render(raw, fmt, rows, texts, config["target_locale"], resx_layout=layout)
                    if use_reference:
                        _require(read_stable_bytes(adapter._path(ref_path), limit=8 << 20) == ref_data)
        _current(server, ws, original)
        if use_reference:
            _require(_template(original[0], origin["reference"]) == (reference_item, ref_bytes))
        _require(_template(original[0], origin) == (item, raw))
        _, final_config, _, final_options = _snapshot(ws, version)
        _require(final_config == config and final_options == options)
        return payload, fmt


def handle(handler, ws, data):
    """Call only inside the normal do_POST session, CSRF, origin and JSON checks."""
    server = handler.server
    if not _registered(server, ws):
        handler.json({"error": "exportUnavailable"}, 403)
        return
    if not isinstance(data, dict):
        handler.json({"error": "invalid_body"}, 400)
        return
    supplied = "folder" in data
    listing = data.get("action") == "options"
    if not (isinstance(data.get("version"), str) and _HASH.fullmatch(data["version"]) and (
            (listing and set(data) == {"action", "version"}) or
            (data.get("action") == "download" and set(data) - {"folder", "reference"} == {"action", "version", "part", "stamp"}
             and ("reference" not in data or data["reference"] is True)
             and (not supplied or isinstance(data["folder"], str) and 0 < len(data["folder"]) <= 400)
             and isinstance(data["stamp"], str) and _HASH.fullmatch(data["stamp"])
             and (data["part"] is None or type(data["part"]) is int and 1 <= data["part"] <= 16)))):
        handler.json({"error": "invalid_body"}, 400)
        return
    try:
        projects = server.browser_projects
        original = _original(server, ws) if ws.root.parent in projects.originals else None
        with job.project_lock(ws.root, "format-options", write_status=False, thread_wait=2.0):
            record, _, _, options = _snapshot(ws, data["version"])
        if listing:
            _require(handler.has_session())
            handler.json(options if original else {**options, "needs_folder": True})
            return
        _require(options["stamp"] == data["stamp"])
        option = _selection(options, data)
        # Do not keep a project lock during a potentially long native dialogue.
        _require(handler.has_session() and _PICKER.acquire(blocking=False))
        try:
            if original:
                _require(not supplied or Path(data["folder"]) == original[0])
                selected = confirm_folder(str(original[0]))
            elif supplied:
                selected = confirm_folder(data["folder"])
            else:
                from .disc_session import choose
                selected = choose("folder")
        finally:
            _PICKER.release()
        if not selected:
            handler.reply(b"", "application/octet-stream", status=204)
            return
        if not original:
            from ..core.model_setup import _local_path
            _require(handler.has_session() and _registered(server, ws))
            root = Path(_local_path(str(selected)))
            pin = project_storage._directory(root)
            item, _ = adapter._select(record, data["part"])
            entry, raw = _template(root, item)
            _require(adapter._sha(raw) == item["sha256"])
            if option["format"] == "json":
                reference, other = _template(root, item["reference"])
                _require(entry[0] != reference[0])
                _check_json_pair(item, raw, other, record["external"]["reference_locale"])
            _require(os.path.samestat(pin, project_storage._directory(root)))
            with projects.lock:
                _require(handler.has_session() and ws.root.parent not in projects.originals)
                original = projects.originals[ws.root.parent] = (root, pin)
        _require(handler.has_session() and Path(selected) == original[0])
        payload, fmt = _download(server, ws, original, data)
        _require(_registered(server, ws) and handler.has_session())
    except _PairConflict as exc:
        if _registered(server, ws) and handler.has_session():
            handler.json({"error": exc.args[0]}, 409)
        else:
            handler.json({"error": "exportUnavailable"}, 403)
        return
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, RuntimeError, RecursionError):
        handler.json({"error": "exportUnavailable"}, 409)
        return
    handler.reply(payload, "application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="translation.{fmt}"'})
