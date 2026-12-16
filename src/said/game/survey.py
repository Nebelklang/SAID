"""Read-only census of a game install folder that has no profile."""
import json
import os
import time
from pathlib import Path

from said.game import unreal_iostore
from said.game.adapters import UNREAD, UNREAD_LIMIT

SCHEMA = "said.game.survey.v1"
CATALOG_LIMIT = 16 * 1024 * 1024
AUDIO = {".wav", ".ogg", ".mp3", ".flac", ".aiff"}
CONTAINERS = {"unity_bundle", "fsb5", "wwise_bank", "godot_pck", "rage_rpf", "zip", "iostore_toc"}
XNA_LIBRARIES = {"monogame.framework.dll", "fna.dll"}
RPF = (b"RPF7", b"RPF8", b"RPF9", b"7FPR", b"8FPR", b"9FPR")
REPARSE = 0x400


def _signature(head, ext):
    if head.startswith(b"UnityFS\0"):
        return "unity_bundle"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "riff_wave"
    for magic, name in ((b"OggS", "ogg"), (b"FSB5", "fsb5"), (b"BKHD", "wwise_bank"), (b"GDPC", "godot_pck")):
        if head.startswith(magic):
            return name
    if head[:4] in RPF:
        return "rage_rpf"
    if ext == ".resources" and head[:4] == b"\xd0\x00\x00\x0d":
        return "id_resources"
    if head[:2] == b"PK" and head[2:4] in (b"\x03\x04", b"\x05\x06", b"\x07\x08"):
        return "zip"
    if head[:2] == b"MZ":
        return "pe"
    if ext == ".json" and head.removeprefix(b"\xef\xbb\xbf").lstrip()[:1] in (b"{", b"["):
        return "json"
    return None


def _unity_version(path):
    try:
        with open(path, "rb") as handle:
            head = handle.read(512)
    except OSError:
        return None
    if not head.startswith(b"UnityFS\0") or len(head) < 13:
        return None
    parts = head[12:].split(b"\0", 2)
    if len(parts) < 3:
        return None
    try:
        revision = parts[1].decode("ascii")
    except UnicodeDecodeError:
        return None
    return revision or None


def _ranked(counter, key, limit=50):
    rows = [{key: name, "entries": count} for name, count in counter.items()]
    return sorted(rows, key=lambda row: (-row["entries"], row[key]))[:limit]


def _catalog(path, rel):
    try:
        with open(path, "rb") as handle:
            data = json.loads(handle.read(CATALOG_LIMIT).decode("utf-8-sig"))
        ids = data["m_InternalIds"]
        if not isinstance(ids, list):
            raise ValueError("m_InternalIds")
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {"source": rel, "error": "unreadable"}
    extensions, directories, audio_directories = {}, {}, {}
    entries = audio = 0
    for item in ids:
        if not isinstance(item, str):
            continue
        entries += 1
        segments = item.replace("\\", "/").split("/")
        ext = os.path.splitext(segments[-1])[1].lower() or "(none)"
        directory = "/".join(segments[:-1][:4]) or "(root)"
        extensions[ext] = extensions.get(ext, 0) + 1
        directories[directory] = directories.get(directory, 0) + 1
        if ext in AUDIO:
            audio += 1
            audio_directories[directory] = audio_directories.get(directory, 0) + 1
    return {"source": rel, "entries": entries, "by_extension": _ranked(extensions, "ext"),
            "by_directory": _ranked(directories, "directory"),
            "audio": {"entries": audio, "by_directory": _ranked(audio_directories, "directory")}}


def _engine(found, directories, signatures):
    unity = found["unity_manager"] or found["unity_dll"]
    options = []
    if unity:
        bundles = sorted(found["bundles"])
        version = _unity_version(found["root"] / bundles[0]) if bundles else None
        options.append(("unity", version, "evidenced" if found["unity_manager"] else "candidate",
                        found["unity_manager"] + found["unity_dll"]))
    if found.get("iostore"):
        options.append(("unreal", None, "evidenced", found["iostore"]))
    elif found["pak"] and "engine" in directories:
        options.append(("unreal", None, "evidenced", [directories["engine"]] + found["pak"]))
    if signatures.get("godot_pck") or found["pck"]:
        options.append(("godot", None, "evidenced" if signatures.get("godot_pck") else "candidate",
                        found["godot"] + found["pck"]))
    if "renpy" in directories or found["rpa"]:
        options.append(("renpy", None, "evidenced" if "renpy" in directories else "candidate",
                        ([directories["renpy"]] if "renpy" in directories else []) + found["rpa"]))
    if signatures.get("rage_rpf"):
        options.append(("rage", None, "evidenced", found["rage"]))
    if found["idtech"]:
        options.append(("idtech", None, "candidate", found["idtech"]))
    if found["xna_dll"] or len(found["xnb"]) >= 5:  # content files alone are a hint; the framework library settles it
        options.append(("xna", None, "evidenced" if found["xna_dll"] and found["xnb"] else "candidate",
                        found["xna_dll"] + found["xnb"]))
    if not options:
        return {"family": "unknown", "version": None, "status": "unknown", "evidence": []}
    options.sort(key=lambda row: row[2] != "evidenced")
    family, version, status, evidence = options[0]
    return {"family": family, "version": version, "status": status, "evidence": sorted(evidence)[:10]}


def survey(root, *, max_entries=50000, max_seconds=25.0, max_depth=12):
    base = Path(root).resolve()
    if not base.is_dir():
        raise ValueError("Survey root is not a directory")
    started = time.monotonic()
    files = size = dir_count = skipped = errors = 0
    extensions, signatures, containers, largest, unread = {}, {}, [], [], {}
    directories, narrative, catalogs = {}, {}, []
    toc_reports = []
    has_ucas = has_utoc = False
    found = {"root": base, "iostore": [], "unity_manager": [], "unity_dll": [], "bundles": [], "pak": [], "pck": [],
             "rpa": [], "godot": [], "rage": [], "idtech": [], "xna_dll": [], "xnb": []}
    stopped = depth_cut = None
    seen = 0
    stack = [("", 0)]
    while stack and not stopped:
        rel_dir, depth = stack.pop()
        try:
            with os.scandir(base / rel_dir if rel_dir else base) as handle:
                entries = sorted(handle, key=lambda item: item.name)
        except OSError:
            errors += 1
            continue
        subdirs = []
        for entry in entries:
            if seen >= max_entries:
                stopped = "max_entries"
            elif time.monotonic() - started >= max_seconds:
                stopped = "max_seconds"
            if stopped:
                break
            seen += 1
            rel = rel_dir + "/" + entry.name if rel_dir else entry.name
            try:
                info = entry.stat(follow_symlinks=False)
                if entry.is_symlink() or getattr(info, "st_file_attributes", 0) & REPARSE:
                    skipped += 1
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                errors += 1
                continue
            lower = entry.name.lower()
            if is_dir:
                dir_count += 1
                directories.setdefault(lower, rel)
                if depth + 1 > max_depth:
                    depth_cut = True
                else:
                    subdirs.append((rel, depth + 1))
                continue
            files += 1
            size += info.st_size
            ext = os.path.splitext(lower)[1]
            row = extensions.setdefault(ext or "(none)", [0, 0])
            row[0] += 1
            row[1] += info.st_size
            largest.append((info.st_size, rel))
            if len(largest) > 400:
                largest = sorted(largest, key=lambda item: (-item[0], item[1]))[:20]
            try:
                if ext == ".ucas":
                    head = b""
                else:
                    with open(entry.path, "rb") as stream:
                        head = stream.read(16)
            except OSError:
                errors += 1
                head = b""
            kind = _signature(head, ext)
            if ext == ".ucas":
                has_ucas = True
            if ext == ".utoc":
                has_utoc = True
            if ext == ".utoc" and head == unreal_iostore.MAGIC:
                report = unreal_iostore.inspect(entry.path)
                toc_reports.append(report)
                if report["state"] == "layout":
                    found["iostore"].append(rel)
                kind = "iostore_toc"
            if ext in UNREAD and kind not in ("zip", "unity_bundle", "id_resources"):
                row = unread.setdefault(ext, [0, 0])
                row[0] += 1
                row[1] += info.st_size
            if kind:
                signatures[kind] = signatures.get(kind, 0) + 1
                if kind in CONTAINERS:
                    containers.append({"path": rel, "kind": kind, "bytes": info.st_size, "adapter": None})
                    if kind == "iostore_toc":
                        containers[-1]["layout_state"] = report["state"]
                if kind == "unity_bundle":
                    found["bundles"].append(rel)
                elif kind == "godot_pck":
                    found["godot"].append(rel)
                elif kind == "rage_rpf":
                    found["rage"].append(rel)
            if kind == "id_resources":
                found["idtech"].append(rel)
            if (kind == "zip" and ext in {".pk3", ".pk4"} and depth <= 3
                    and rel_dir.rsplit("/", 1)[-1].lower() == "base"):
                found["idtech"].append(rel)
            if lower == "globalgamemanagers" and rel_dir.lower().endswith("_data"):
                found["unity_manager"].append(rel)
            elif lower == "unityplayer.dll":
                found["unity_dll"].append(rel)
            elif lower in XNA_LIBRARIES or lower.startswith("microsoft.xna.framework"):
                found["xna_dll"].append(rel)
            elif ext == ".xnb":
                if len(found["xnb"]) < 10:
                    found["xnb"].append(rel)
            elif ext == ".pak":
                found["pak"].append(rel)
            elif ext == ".pck":
                found["pck"].append(rel)
            elif ext == ".rpa":
                found["rpa"].append(rel)
            if rel.lower().endswith("streamingassets/aa/catalog.json"):
                catalogs.append(rel)
            system = None
            if lower == "ink-libraries.dll":
                system = "ink"
            elif lower.startswith("yarnspinner") and ext == ".dll":
                system = "yarn"
            elif ext in {".rpy", ".rpyc"}:
                system = "renpy_script"
            elif ext == ".locres":
                system = "unreal_localisation"
            if system:
                narrative.setdefault(system, []).append(rel)
        stack.extend(reversed(subdirs))
    if not stopped and depth_cut:
        stopped = "max_depth"
    found["unity_manager"].sort()
    found["bundles"].sort()
    containers.sort(key=lambda item: item["path"])
    top = sorted(largest, key=lambda item: (-item[0], item[1]))[:20]
    catalog = _catalog(base / sorted(catalogs)[0], sorted(catalogs)[0]) if catalogs else None
    result = {
        "schema": SCHEMA, "root_name": base.name, "complete": stopped is None, "stopped_by": stopped,
        "totals": {"files": files, "bytes": size, "directories": dir_count, "lower_bound": stopped is not None or errors > 0},
        "skipped_links": skipped, "unreadable": errors,
        "unread": [{"extension": ext, "files": row[0], "bytes": row[1]} for ext, row in
                   sorted(unread.items(), key=lambda item: (-item[1][1], item[0]))[:UNREAD_LIMIT]],
        "extensions": [{"ext": ext, "files": row[0], "bytes": row[1]} for ext, row in
                       sorted(extensions.items(), key=lambda item: (-item[1][1], item[0]))],
        "largest": [{"path": rel, "bytes": count} for count, rel in top],
        "signatures": dict(sorted(signatures.items())),
        "containers": containers[:1000], "containers_total": len(containers),
        "engine": _engine(found, directories, signatures),
        "declared_assets": catalog,
        "narrative_systems": [{"system": name, "evidence": sorted(paths)[:10]}
                              for name, paths in sorted(narrative.items())],
    }
    if not stopped and has_ucas and not has_utoc:
        result["iostore"] = {**unreal_iostore.summary([]), "no_toc": True}
    elif toc_reports:
        result["iostore"] = unreal_iostore.summary(toc_reports)
    return json.loads(json.dumps(result))
