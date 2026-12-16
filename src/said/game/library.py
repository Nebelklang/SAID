"""One table per folder of game installs: what SAID finds in each game, so a person sees where a dub is feasible."""
import json
import os
import stat
import threading
import time
from pathlib import Path

from said.game import adapters, lines, survey

SCHEMA = "said.game.library.v1"
MIN_FILES = 3
VERDICTS = ("text_and_voice", "text_only", "voice_only", "unclassified_audio", "nothing_found", "unread_formats",
            "reader_missing",
            "failed")
UNREAD_ROWS = 5
REPARSE = 0x400
KINDS = ("game", "application")
STRUCTURE_ENTRIES = 20000  # most entries the structure walk looks at; a longer folder is "not fully known"
STRUCTURE_DEPTH = 4
CONFIG_EXTENSIONS = {".cfg", ".ini", ".conf", ".reg", ".toml", ".yaml", ".yml", ".properties"}
REDIST_EXTENSIONS = {".msi", ".cab", ".msu"}
VR_PREFIXES = ("vrserver", "vrmonitor", "vrdashboard", "vrcompositor")
VR_LAUNCH_TYPES = ("utility", "overlay", "dashboard")
MANIFEST_BYTES = 64 * 1024


def _plain_directory(entry):
    try:
        info = entry.stat(follow_symlinks=False)
        return (entry.is_dir(follow_symlinks=False) and not entry.is_symlink()
                and not getattr(info, "st_file_attributes", 0) & REPARSE)
    except OSError:
        return False


def _linked(entry):
    """Whether a directory entry is a link or junction (to a folder or to nothing)."""
    try:
        info = entry.stat(follow_symlinks=False)
        return entry.is_symlink() or bool(getattr(info, "st_file_attributes", 0) & REPARSE)
    except OSError:
        return False


def _has_files(path, minimum=MIN_FILES):
    """Whether a folder holds at least `minimum` files below it; the count stops as soon as it is reached."""
    found, stack = 0, [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as handle:
                for entry in handle:
                    if _plain_directory(entry):
                        stack.append(entry.path)
                    elif not entry.is_symlink():
                        found += 1
                        if found >= minimum:
                            return True
        except OSError:
            continue
    return False


def candidates(root, *, limit=200, follow_links=False):
    """Sub-folders worth scanning (sorted by name) and the ones left out with their reason.

    A top-level link or junction to a folder is listed as skipped with reason link, unless `follow_links` is set: then
    it is a candidate like any other. Links inside a game folder are never followed.
    """
    base = Path(root)
    if not base.is_dir():
        raise ValueError("Library root is not a directory")
    if type(limit) is not int or limit < 1:
        raise ValueError("Limit must be a positive number")
    names, linked, broken = [], [], []
    with os.scandir(base) as handle:
        for entry in handle:
            if _plain_directory(entry):
                names.append(entry.name)
            elif _linked(entry):
                if not os.path.exists(entry.path):  # the target is gone: a removed folder or an unplugged drive
                    broken.append(entry.name)
                elif os.path.isdir(entry.path):  # a link or junction to a folder elsewhere: never hidden
                    (names if follow_links else linked).append(entry.name)
    names.sort()
    chosen, skipped = [], [{"name": name, "reason": "limit"} for name in names[limit:]]
    skipped.extend({"name": name, "reason": "link"} for name in linked)
    skipped.extend({"name": name, "reason": "unavailable"} for name in broken)
    for name in names[:limit]:
        if _has_files(base / name):
            chosen.append(base / name)
        else:
            skipped.append({"name": name, "reason": "empty"})
    return chosen, sorted(skipped, key=lambda row: row["name"])


def _structure(path, signatures=()):
    """Keep classification shallow. Below its limit follow only declared marker branches."""
    branches = set()
    markers = set()
    for signature in signatures:
        for key in ("required_relative_paths", "negative_guards"):
            for name in signature[key]:
                if name.count("/") < STRUCTURE_DEPTH:
                    continue
                markers.add(name)
                parent = name.rpartition("/")[0]
                while parent and parent not in branches:
                    branches.add(parent)
                    parent = parent.rpartition("/")[0]
    files, folders, unchecked, seen = [], set(), set(), 0
    marker_files, extended = set(), set()
    stack = [(str(path), 0, "")]
    deeper = []
    while stack or deeper:
        # Preserve the shallow classifier's order and budget before spending
        # the remaining entries on exact branches below its depth limit.
        folder, depth, rel = (stack or deeper).pop()
        try:
            with os.scandir(folder) as handle:
                for entry in handle:
                    seen += 1
                    if seen > STRUCTURE_ENTRIES:
                        return {"files": files, "folders": folders, "complete": False, "unchecked": {""},
                                "marker_files": marker_files}
                    name = rel + entry.name.lower()
                    if depth >= STRUCTURE_DEPTH and name not in branches and name not in markers:
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        unchecked.add(name)
                        continue
                    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & REPARSE:
                        unchecked.add(name)
                    elif stat.S_ISDIR(info.st_mode):
                        if depth < STRUCTURE_DEPTH:
                            folders.add(name)
                        if depth + 1 < STRUCTURE_DEPTH:
                            stack.append((entry.path, depth + 1, name + "/"))
                        elif name in branches:
                            deeper.append((entry.path, depth + 1, name + "/"))
                            if depth + 1 == STRUCTURE_DEPTH:
                                extended.add(name)
                        else:
                            unchecked.add(name)
                    elif stat.S_ISREG(info.st_mode):
                        if depth < STRUCTURE_DEPTH:
                            files.append(name)
                        else:
                            marker_files.add(name)
        except OSError:
            unchecked.add(rel.rstrip("/"))
    result = {"files": files, "folders": folders, "complete": not (unchecked or extended),
              "unchecked": unchecked | extended}
    if extended:
        result.update(marker_files=marker_files, marker_paths=markers, marker_unchecked=unchecked)
    return result


def _unknown():
    return {"state": "unknown", "game_id": None, "profile_ids": []}


def identify(structure, signatures=()):
    """Match verified relative file markers, without inferring a store, build or edition."""
    files = set(structure["files"]).union(structure.get("marker_files", ()))
    unchecked = set() if structure["complete"] else structure.get("unchecked") or {""}
    markers = structure.get("marker_paths", ())

    def unobserved(name):
        # Only the requested paths may rely on the targeted extension.
        skipped = structure["marker_unchecked"] if name in markers else unchecked
        while name:
            if name in skipped:
                return True
            name = name.rpartition("/")[0]
        return "" in skipped

    games, profiles, labels, unresolved = set(), set(), set(), set()
    for signature in signatures:
        required = set(signature["required_relative_paths"])
        guards = signature["negative_guards"]
        if len(required) < 2 or not files.isdisjoint(guards):
            continue
        missing = required - files
        if missing and not all(unobserved(name) for name in missing):
            continue
        if missing or any(unobserved(guard) for guard in guards):
            unresolved.add(signature["game_id"])
            continue
        games.add(signature["game_id"])
        profiles.add(signature["profile_id"])
        if signature.get("display_name"):
            labels.add(signature["display_name"])
    if len(games) > 1:
        return {"state": "ambiguous", "game_id": None, "profile_ids": sorted(profiles)}
    if not games or unresolved - games:
        return _unknown()
    hit = {"state": "matched", "game_id": next(iter(games)), "profile_ids": sorted(profiles)}
    if len(labels) == 1:
        hit["display_name"] = next(iter(labels))
    return hit


def _base(name):
    return name.rsplit("/", 1)[-1]


def _extension(name):
    return os.path.splitext(name)[1]


def _marked_manifest(path, relative):
    try:
        with open(os.path.join(path, *relative.split("/")), "rb") as handle:
            data = json.loads(handle.read(MANIFEST_BYTES).decode("utf-8-sig"))
        apps = data["applications"]
        return any(isinstance(app, dict) and (app.get("is_dashboard_overlay") is True
                                              or str(app.get("launch_type", "")).lower() in VR_LAUNCH_TYPES)
                   for app in apps)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def classify(path, *, engine=None, lines=0, voiced=0, dialogue=0, interface=0, audio_files=0, structure=None):
    """Decide `(kind, reason)` of a scanned folder from its layout and numbers, never from a product name.

    Rules, in this order; every one needs no spoken dialogue and no voiced line, and the default is `game`:
    1. `vr_runtime`: a top-level `drivers` folder together with a `bin` folder holding a vrserver/vrmonitor-style
       program, or a `.vrmanifest` file that marks an application as dashboard, overlay or utility.
    2. `creative_tool`: no engine, a program next to the top level, and a bundled interpreter (a top-level `python*`
       folder, `lib/site-packages` or `scripts/addons`).
    3. `redistributable_only` / `config_only`: no engine, no audio, and every file (all known) is an installer or
       redistributable, or a plain configuration file.
    4. `tool_marker_interface_only`: no engine, all text is interface, and a weak tool marker holds (top-level
       `drivers` or `python*` folder, or `scripts` next to a program).
    """
    if dialogue or voiced:
        return "game", "default"
    found = structure if structure is not None else _structure(path)
    files, folders = found["files"], found["folders"]
    top_folders = {name for name in folders if "/" not in name}
    top_files = [name for name in files if "/" not in name]
    has_program = any(_extension(name) == ".exe" for name in top_files)
    no_engine = engine in (None, "unknown")
    if "drivers" in top_folders and "bin" in top_folders and any(
            name.startswith("bin/") and _base(name).startswith(VR_PREFIXES) for name in files):
        return "application", "vr_runtime"
    if any(_extension(name) == ".vrmanifest" and _marked_manifest(path, name) for name in files[:5000]):
        return "application", "vr_runtime"
    interpreter = (any(name.startswith("python") for name in top_folders)
                   or any(name.endswith("lib/site-packages") or name.endswith("scripts/addons") for name in folders))
    if no_engine and has_program and interpreter:
        return "application", "creative_tool"
    if no_engine and not audio_files and found["complete"] and files:
        redist = [name for name in files if _extension(name) in REDIST_EXTENSIONS or "redist" in _base(name)]
        config = [name for name in files if _extension(name) in CONFIG_EXTENSIONS]
        if len(redist) + len(config) == len(files) and not any(name in config for name in redist):
            return "application", "redistributable_only" if redist else "config_only"
    weak = ("drivers" in top_folders or any(name.startswith("python") for name in top_folders)
            or ("scripts" in top_folders and has_program))
    if no_engine and weak and lines and lines == interface:
        return "application", "tool_marker_interface_only"
    return "game", "default"


def _verdict(count, with_text, voiced, unread, audio=0):
    if not count:
        if unread:
            return "unread_formats"
        return "unclassified_audio" if audio else "nothing_found"  # sound files, but nothing marks them as speech
    if not with_text:
        return "voice_only"
    return "text_and_voice" if voiced else "text_only"


def verdict_for(document):
    """The verdict of a lines document, by the same rule the library overview uses."""
    totals = document["totals"]
    audio = sum(1 for row in document.get("_assets", {}).values() if row["kind"] == "audio")
    if not totals["lines"] and document.get("missing_readers"):
        return "reader_missing"  # containers were found, but the optional reader for them is not installed
    return _verdict(totals["lines"], totals["lines"] - totals["without_text"], totals["voiced"],
                    bool(document["unread"]), audio)


def _scan(path, auto_install, out, signatures=()):
    try:
        structure = _structure(path, signatures) if signatures else None
        if signatures:
            out["identification"] = identify(structure, signatures)
        try:
            engine = survey.survey(path)
        except Exception:  # the engine guess is a bonus; the lines scan decides
            engine = None
        document = lines.index(path, auto_install=auto_install)
        totals = document["totals"]
        unread = [{"extension": row["extension"], "files": row["files"]} for row in document["unread"][:UNREAD_ROWS]]
        family = engine["engine"]["family"] if engine else None
        audio = sum(1 for row in document.get("_assets", {}).values() if row["kind"] == "audio")
        kind, reason = classify(path, engine=family, lines=totals["lines"], voiced=totals["voiced"],
                                dialogue=totals["dialogue"], interface=totals["interface"], audio_files=audio,
                                structure=structure)
        out["row"] = {
            "engine": None if family in (None, "unknown") else family,
            "engine_status": engine["engine"]["status"] if engine else None,
            "files": engine["totals"]["files"] if engine else None,
            "lines": totals["lines"], "voiced": totals["voiced"], "unvoiced": totals["unvoiced"],
            "without_text": totals["without_text"], "dialogue": totals["dialogue"], "interface": totals["interface"],
            "scenes": len(document["scenes"]), "speakers": len(document["speakers"]), "audio_files": audio,
            "missing_readers": [row["id"] for row in document.get("missing_readers", [])],
            "languages": sorted({row["language"] for row in document["languages"] if row["language"]}),
            "audio_languages": sorted({clip["language"] for row in document["lines"] for clip in row["audio"]
                                       if clip.get("language")}),
            "complete": bool(document["complete"]), "unread": unread, "truncated": bool(document["truncated"]),
            "verdict": verdict_for(document), "kind": kind, "kind_reason": reason}
    except adapters.ReaderMissing as error:  # only containers of a reader that is not installed
        out["row"] = {**_failed("", None, 0), "verdict": "reader_missing", "missing_readers": [error.adapter_id]}
        del out["row"]["name"], out["row"]["seconds"], out["row"]["error"]
    except Exception as error:
        out["error"] = type(error).__name__


def _failed(name, error, seconds):
    return {"name": name, "engine": None, "engine_status": None, "files": None, "lines": 0, "voiced": 0, "unvoiced": 0,
            "without_text": 0, "dialogue": 0, "interface": 0, "scenes": 0, "speakers": 0, "audio_files": 0, "missing_readers": [],
            "languages": [],
            "audio_languages": [], "complete": False, "unread": [], "truncated": False, "seconds": seconds,
            "verdict": "failed", "error": error, "kind": "game", "kind_reason": "default"}


def scan_one(path, *, seconds, auto_install=None, signatures=()):
    """Scan one game folder in a worker thread within a time budget; returns `(row, abandoned_thread)`.

    The row is a normal overview row, or a failed row (error Timeout or the exception name). A scan cannot be
    interrupted safely: on a timeout the thread is returned still alive so the caller can track it.
    """
    if not seconds > 0:
        raise ValueError("Seconds per game must be positive")
    path = Path(path)
    out = {}
    started = time.monotonic()
    signatures = tuple(signatures)
    worker = threading.Thread(target=_scan, args=(path, auto_install, out, signatures), daemon=True)
    worker.start()
    worker.join(seconds)
    elapsed = round(time.monotonic() - started, 1)
    timed_out = worker.is_alive()
    if timed_out:
        row = _failed(path.name, "Timeout", elapsed)
    elif "row" in out:
        row = {"name": path.name, **out["row"], "seconds": elapsed}
    else:
        row = _failed(path.name, out.get("error", "Error"), elapsed)
    if signatures:
        row["identification"] = _unknown() if timed_out else out.get("identification", _unknown())
    return row, worker if timed_out else None


def _overrides(applications, game_folders):
    forced = {}
    for names, kind in ((applications, "application"), (game_folders, "game")):
        for name in names or ():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("A folder name must be a non-empty string")
            key = name.strip().casefold()
            if forced.get(key, kind) != kind:
                raise ValueError("A folder cannot be both an application and a game")
            forced[key] = kind
    return forced


def overview(root, *, limit=200, seconds_per_game=120, auto_install=None, follow_links=False, applications=(),
             game_folders=(), signatures=()):
    """Scan every sub-folder of `root` as a game install and tabulate what SAID finds; nothing is written.

    Each game runs in a worker thread because a scan cannot be interrupted safely: a game over `seconds_per_game`
    is marked failed with error Timeout and its thread is left to finish on its own. While more than one such
    thread is still alive, the next game waits up to one more budget, and if they remain the overview stops and
    lists the games not started in `skipped` with reason time. `follow_links` also scans top-level links.
    Every row has a `kind` (game or application, see `classify`); `applications` and `game_folders` are folder names
    (case-insensitive) that force a kind and beat the rules. Totals of lines, voice and verdicts cover games only.
    """
    if not seconds_per_game > 0:
        raise ValueError("Seconds per game must be positive")
    forced = _overrides(applications, game_folders)
    signatures = tuple(signatures)
    chosen, skipped = candidates(root, limit=limit, follow_links=follow_links)
    games, abandoned = [], []
    for position, path in enumerate(chosen):
        alive = [thread for thread in abandoned if thread.is_alive()]
        if len(alive) > 1:
            deadline = time.monotonic() + seconds_per_game
            for thread in alive:
                thread.join(max(0.0, deadline - time.monotonic()))
            if sum(thread.is_alive() for thread in alive) > 1:
                skipped.extend({"name": later.name, "reason": "time"} for later in chosen[position:])
                break
        row, worker = scan_one(path, seconds=seconds_per_game, auto_install=auto_install, signatures=signatures)
        if worker is not None:
            abandoned.append(worker)
        if row["name"].casefold() in forced:
            row["kind"], row["kind_reason"] = forced[row["name"].casefold()], "user_" + forced[row["name"].casefold()]
        games.append(row)
    only = [row for row in games if row["kind"] == "game"]
    counts = {name: sum(1 for row in only if row["verdict"] == name) for name in VERDICTS}
    return {"schema": SCHEMA, "games": games,
            "totals": {"games": len(only), "applications": len(games) - len(only), **counts,
                       "lines": sum(row["lines"] for row in only), "voiced": sum(row["voiced"] for row in only)},
            "skipped": sorted(skipped, key=lambda row: row["name"])}
