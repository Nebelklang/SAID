"""Import explicit English manifests and opaque blind comparison folders.

Only declared evidence is read. No ancestor scanning, method-name heuristics,
automatic quality scoring or source mutation takes place.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
from pathlib import Path


def load_json(path: Path):
    from .files import read_stable_bytes

    return json.loads(read_stable_bytes(path, limit=1024 * 1024).decode("utf-8-sig"))


def _file_reference(path: Path, raw: bytes) -> dict:
    return {"path": str(path.resolve()), "sha256": hashlib.sha256(raw).hexdigest()}


def file_ref(path: Path) -> dict:
    from .files import read_stable_bytes

    return _file_reference(path, read_stable_bytes(path, limit=1024 * 1024))


def _under(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or any(p.startswith("_") for p in path.relative_to(root).parts):
        raise ValueError("Comparison folder is outside the permitted import")
    return path


def _reference(value: str, base: Path) -> Path:
    return (base / Path(value)).resolve()


def evidence_adapter(root: Path, declarations: list[dict], sources: dict) -> tuple[dict, list[dict]]:
    """Bind declared evidence by full path and optional decoded-PCM identity.

    An evidence document may have ``candidates`` rows containing ``source``,
    optional ``pcm_sha256`` and a short ``observation``. A matching path without
    a matching PCM hash proves only a declared source relationship. It never
    proves acoustic quality or release approval. Only supported, PCM-bound
    projections of declared findings are exposed.
    """
    from .audio import read_pcm
    from .files import read_stable_bytes
    from .findings import project_findings

    result = {"status": "No evidence declared", "candidates": {}}
    refs = []
    for label, source in sources.items():
        result["candidates"][label] = {"source": str(source), "status": "Origin not established", "evidence": []}
    for declaration in declarations:
        path = _under(root, declaration["path"])
        raw = read_stable_bytes(path, limit=1024 * 1024)
        ref = _file_reference(path, raw)
        document = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(document, dict) or not isinstance(document.get("candidates", []), list):
            raise ValueError("Invalid evidence document")
        refs.append(ref)
        for row in document.get("candidates", []):
            if not isinstance(row, dict) or not isinstance(row.get("source"), str):
                raise ValueError("Invalid evidence candidate")
            source = _reference(row["source"], path.parent)
            for label, expected in sources.items():
                if source != expected.resolve():
                    continue
                entry = {"reference": ref, "binding": "declared-path-only"}
                claimed_hash = row.get("pcm_sha256")
                findings = row.get("findings")
                if claimed_hash:
                    try:
                        actual, _, _ = read_pcm(
                            source, include_file_sha256=isinstance(findings, dict) and "tts_asr_qc" in findings,
                        )
                    except (OSError, ValueError, RuntimeError):
                        entry["binding"] = "source-unreadable"
                    else:
                        entry["binding"] = "pcm-match" if actual["sha256"] == claimed_hash else "pcm-mismatch"
                        if entry["binding"] == "pcm-match":
                            projected = project_findings(findings, actual)
                            if projected:
                                entry["findings"] = projected
                                entry["finding_pins"] = {"pcm_sha256": actual["sha256"]}
                                if "pronunciation" in projected:
                                    entry["finding_pins"]["file_sha256"] = actual["file_sha256"]
                observation = row.get("observation")
                if isinstance(observation, str):
                    entry["observation"] = observation[:2000]
                result["candidates"][label]["evidence"].append(entry)
                result["candidates"][label]["status"] = "Declared evidence; listening approval remains separate"
    if refs:
        result["status"] = "Explicit evidence references; no automatic acoustic approval"
    return result, refs


def _preview_spec(value, root, path_guard):
    from .mix import TRACKS
    if not isinstance(value, dict) or set(value) != {"occurrence_id", "window_frames", "inputs"}:
        raise ValueError("Invalid mix preview declaration")
    occurrence, window, inputs = value["occurrence_id"], value["window_frames"], value["inputs"]
    if (not isinstance(occurrence, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}", occurrence)
            or not isinstance(window, list) or len(window) != 2 or any(type(frame) is not int for frame in window)
            or not 0 <= window[0] < window[1] or not isinstance(inputs, dict) or inputs.keys() != set(TRACKS)):
        raise ValueError("Invalid mix preview occurrence, window or inputs")
    bindings = {}
    for track in TRACKS:
        ref = inputs[track]
        if (not isinstance(ref, dict) or set(ref) != {"path", "sha256"}
                or not isinstance(ref["path"], str) or not isinstance(ref["sha256"], str)
                or not re.fullmatch(r"[a-f0-9]{64}", ref["sha256"])):
            raise ValueError("Invalid mix preview input pin")
        relative = Path(ref["path"])
        if relative.anchor or ".." in relative.parts or any(":" in part for part in relative.parts):
            raise ValueError("Mix preview path must be relative to the registered root")
        if path_guard:
            path_guard(root / relative)
        bindings[track] = (_under(root, relative), ref["sha256"])
    return {"occurrence_id": occurrence, "window_frames": window, "inputs": bindings}


def import_cases(root: Path, *, path_guard=None) -> list[dict]:
    root = root.resolve()
    if not root.is_dir():
        raise ValueError("Comparison root is not a directory")
    requested = None
    if path_guard is None and not any(root.glob("cases*.json")):
        owner = next((p for p in root.parents if any(p.glob("cases*.json"))), None)
        if owner is not None:
            requested, root = root, owner
        elif any((root / name).is_file() for name in ("original.wav", "A.wav", "B.wav")):
            requested, root = root, root.parent
    from .files import read_stable_bytes

    from . import take_evidence

    cases, open_folders, preview_occurrences = [], set(), set()
    take_cache = {}
    for manifest in sorted(root.glob("cases*.json")):
        if path_guard:
            path_guard(manifest)
        raw = read_stable_bytes(manifest, limit=1024 * 1024)
        manifest_ref = _file_reference(manifest, raw)
        rows = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(rows, list):
            raise ValueError("Comparison manifest must be a list")
        for item in rows:
            line = item["line"]
            if not isinstance(line, str) or not line:
                raise ValueError("Comparison line must be a nonempty string")
            folder_name = item.get("folder", line)
            if path_guard:
                path_guard(root / folder_name)
            folder = _under(root, folder_name)
            open_folders.add(folder)
            if requested is not None and folder != requested:
                continue
            window = item.get("window_s")
            if window is not None and (not isinstance(window, list) or len(window) != 2 or
                    any(type(x) not in (int, float) or not math.isfinite(x) for x in window) or
                    not 0 <= window[0] < window[1] <= 3600):
                raise ValueError("Manifest window requires 0 <= start < end <= 3600 seconds")
            playback_only = item.get("playback_only", False)
            if type(playback_only) is not bool:
                raise ValueError("playback_only must be boolean")
            if "mix_preview" in item:
                if set(item) - {"line", "folder", "mix_preview"}:
                    raise ValueError("A mix preview cannot declare ordinary comparison fields")
                spec = _preview_spec(item["mix_preview"], root, path_guard)
                occurrence = spec["occurrence_id"]
                if occurrence in preview_occurrences:
                    raise ValueError("Duplicate mix preview occurrence")
                preview_occurrences.add(occurrence)
                case_key = [str(manifest.resolve()), occurrence, "mix-preview"]
                ident = hashlib.sha256(json.dumps(case_key).encode()).hexdigest()[:20]
                files = {"O": spec["inputs"]["original_mix"][0], "A": spec["inputs"]["localized_mix"][0]}
                cases.append({"id": ident, "line": line, "root": root, "blind": False,
                              "title": f"{line} / {occurrence}", "question": "", "window": None,
                              "files": files, "sources": {}, "names": {}, "evidence": {},
                              "refs": [manifest_ref], "playback_only": True, "mix_preview": spec})
                continue
            if playback_only:
                if any(field in item for field in ("candidates", "evidence", "take_evidence")):
                    raise ValueError("An original playback case cannot declare comparison candidates or evidence")
                case_key = [str(manifest.resolve()), folder_name, line, "original"]
                ident = hashlib.sha256(json.dumps(case_key).encode()).hexdigest()[:20]
                cases.append({"id": ident, "line": line, "root": root, "blind": False,
                              "title": line, "question": item.get("question", ""), "window": window,
                              "files": {"O": folder / "original.wav"}, "sources": {}, "names": {},
                              "evidence": {}, "refs": [manifest_ref], "playback_only": True})
                continue
            candidates = item["candidates"]
            if not isinstance(candidates, dict) or len(candidates) < 2:
                raise ValueError("An open comparison needs at least two candidates")
            for name in candidates:
                if not isinstance(name, str) or not name or Path(name).name != name or name.startswith("_") or name in (".", ".."):
                    raise ValueError("Candidate name must be one filename component")
            take = ({"take_evidence": take_evidence.load(root, item["take_evidence"], take_cache,
                                                          path_guard=path_guard)}
                    if "take_evidence" in item else {})
            for left, right in itertools.combinations(candidates, 2):
                if path_guard:
                    for name in (left, right):
                        path_guard(manifest.parent / candidates[name])
                    for declaration in item.get("evidence", []):
                        path_guard(root / declaration["path"])
                sources = {"A": _reference(candidates[left], manifest.parent), "B": _reference(candidates[right], manifest.parent)}
                evidence, refs = evidence_adapter(root, item.get("evidence", []), sources)
                case_key = [str(manifest.resolve()), folder_name, line, left, right]
                ident = hashlib.sha256(json.dumps(case_key).encode()).hexdigest()[:20]
                cases.append({"id": ident, "line": line, "root": root, "blind": False,
                              "title": line + " / " + folder.relative_to(root).as_posix() + " / " + left + " vs " + right,
                              "question": item.get("question", "Which candidate is more usable?"), "window": window,
                              "files": {"O": folder / "original.wav", "A": folder / (left + ".wav"), "B": folder / (right + ".wav")},
                              "sources": sources, "names": {"A": left, "B": right}, "evidence": evidence,
                              "refs": [manifest_ref, *refs], **take})
    # Never inspect captions, keys or metadata to discover a blind comparison.
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or folder.name.startswith("_") or folder in open_folders:
            continue
        if path_guard:
            try:
                path_guard(folder)
            except ValueError:
                continue
        if requested is not None and folder != requested:
            continue
        if not (any((folder / name).exists() for name in ("original.wav", "A.wav", "B.wav")) or (root / "_key").is_dir()):
            continue
        ident = hashlib.sha256((str(root) + "/" + folder.name).encode()).hexdigest()[:20]
        cases.append({"id": ident, "line": folder.name, "root": root, "blind": True,
                      "title": folder.name + " / Blind comparison", "question": "Which candidate is more usable?", "window": None,
                      "files": {"O": folder / "original.wav", "A": folder / "A.wav", "B": folder / "B.wav"},
                      "sources": {}, "names": {}, "evidence": {}, "refs": []})
    return cases


def reveal_key(case: dict, *, path_guard=None) -> dict:
    """Read only after a stored decision for the current input version."""
    path = case["root"] / "_key" / "key.json"
    if not path.exists():
        return {"warning": "Key is missing"}
    try:
        if path_guard:
            path_guard(path, key=True)
        data = load_json(path)
    except (OSError, ValueError):
        return {"warning": "Key is unreadable; no other cases revealed"}
    rows = data.get("lines", data) if isinstance(data, dict) else data
    if isinstance(rows, dict):
        matches = [v for k, v in rows.items() if k == case["line"]]
    elif isinstance(rows, list):
        matches = [v for v in rows if isinstance(v, dict) and v.get("line") == case["line"]]
    else:
        matches = []
    if len(matches) != 1 or not isinstance(matches[0], dict):
        return {"warning": "Key cannot be matched uniquely; no other cases revealed"}
    return {"mapping": {k: matches[0][k] for k in ("A", "B") if k in matches[0]}, "reference": file_ref(path)}
