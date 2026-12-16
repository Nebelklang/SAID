"""On-demand, read-only accounting and Explorer dispatch for registered projects."""
from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path
from time import monotonic

from said.core.bible import STATE as BIBLE_STATE
from said.project.sources import _windows_drive_type, _WINDOWS_LOCAL_DRIVES
from said.text.migration import PATHS
from .workspaces import SEALED, plain

# Never resolve a path from the request, an import or a receipt.
_SECTIONS = {
    "export": Path(PATHS["export"]).parent,
    "translations": Path(PATHS["translations"]).parent,
    "context": Path(BIBLE_STATE).parent,
    "preview": Path("preview-review"),
}
_LIMIT = 6000


def _directory(path):
    if not path.is_absolute() or path.parent == path:
        raise ValueError("Invalid root")
    if os.name == "nt" and (not re.fullmatch("[a-zA-Z]:", path.drive)
                            or _windows_drive_type(path.anchor) not in _WINDOWS_LOCAL_DRIVES):
        raise ValueError("Local drive required")
    # Inspect ancestors first. Do not query descendants through a changed junction.
    for part in (*reversed(path.parents), path):
        st = part.lstat()
        if (not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400
                or part.name.rstrip(" .") != part.name or ":" in part.name):
            raise ValueError("Unsafe directory")
    plain(path)
    return st


_JOB_NAME = re.compile(r"job(?:-[2-9]|-[12][0-9]|-3[012]|-[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*)?")


def _folders(server, ws):
    root = ws.root
    identity = _directory(root)
    if not os.path.samestat(identity, ws._root_identity):
        raise ValueError("Project replaced")
    from .project_create import _PROJECT_DIR

    projects = server.browser_projects
    folders = {}
    if (projects is not None and ws.start and root.parent.parent in getattr(projects, "library_roots", (projects.root,))
            and _PROJECT_DIR.fullmatch(root.parent.name)
            and _JOB_NAME.fullmatch(root.name)):
        folders["project"] = root.parent
    folders["workspace"] = root
    if "project" in folders:
        original = getattr(projects, "originals", {}).get(root.parent)
        if original:
            path, pin = original
            try:
                if os.path.samestat(pin, _directory(path)):
                    folders["original"] = path
                    if ws.id in getattr(projects, "dubforge", {}):
                        recordings = path / "Recordings"
                        _directory(recordings)
                        folders["recordings"] = recordings
            except (OSError, ValueError):
                pass
    for key, name in _SECTIONS.items():
        try:
            _directory(root / name)
        except (OSError, ValueError):
            continue
        folders[key] = root / name
    return folders


def _revision(server, ws, path):
    st = _directory(path)
    pin = (server.identity, ws.id, str(path), st.st_dev, st.st_ino)
    return hashlib.sha256(repr(pin).encode("utf-8")).hexdigest()


class _Sizes(dict):
    """Keep the original mapping and tuple contracts for existing callers."""

    def __init__(self, folders):
        super().__init__(dict.fromkeys(folders, 0))
        self.reasons = set()


def _scan(folders):
    """One bounded traversal for both legacy totals and the language breakdown."""
    root = folders.get("project", folders["workspace"])
    shortcuts = {"original", "recordings"}
    external = {path for key, path in folders.items() if key in shortcuts}
    roles = {path: key for key, path in folders.items() if key not in shortcuts}
    sizes = _Sizes(folders)
    if root in external:
        sizes.reasons.add("folder_overlap")
    sections = {path: key for key, path in _SECTIONS.items()}
    breakdown = {}
    seen = set()
    remaining = _LIMIT
    deadline = monotonic() + 1.0
    managed = "project" in folders
    current = folders["workspace"].name if managed else None
    queue = [(root, roles[root], 0, None, roles[root])]

    def finish(reason=None):
        if reason:
            sizes.reasons.add(reason)
        return sizes, bool(sizes.reasons), breakdown

    while queue:
        if monotonic() > deadline:
            return finish("deadline")
        folder, role, depth, version, category = queue.pop()
        try:
            _directory(folder)
            if monotonic() > deadline:
                return finish("deadline")
            with os.scandir(folder) as entries:
                for entry in entries:
                    if remaining <= 0:
                        return finish("entry_limit")
                    if monotonic() > deadline:
                        return finish("deadline")
                    remaining -= 1
                    name = entry.name
                    if (name.casefold().rstrip(" .") in SEALED or name.rstrip(" .") != name
                            or ":" in name):
                        sizes.reasons.add("protected_name")
                        continue
                    # DirEntry.stat reports a zero file ID on Windows.
                    path = Path(entry.path)
                    # A shortcut may itself be below the project. Never descend
                    # into it solely because its parent was included in the walk.
                    if path in external:
                        if path in roles or (managed and depth == 0 and _JOB_NAME.fullmatch(name)):
                            sizes.reasons.add("folder_overlap")
                        continue
                    try:
                        st = path.lstat()
                    except (OSError, ValueError):
                        sizes.reasons.add("unreadable")
                        continue
                    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                        sizes.reasons.add("link")
                    elif stat.S_ISDIR(st.st_mode):
                        if depth >= 12:
                            sizes.reasons.add("depth_limit")
                            continue
                        child = roles.get(path, role)
                        language, section = version, category
                        if managed and depth == 0 and _JOB_NAME.fullmatch(name):
                            language = current if child == "workspace" else name
                            section = "workspace"
                            if child != "workspace":
                                child = "siblings"
                                sizes.setdefault(child, 0)
                            breakdown.setdefault(language, {})
                        elif role == "siblings":
                            section = sections.get(path.relative_to(root / version), category)
                        else:
                            section = child
                        queue.append((path, child, depth + 1, language, section))
                    elif stat.S_ISREG(st.st_mode):
                        if not st.st_ino and getattr(st, "st_nlink", 1) > 1:
                            sizes.reasons.add("unknown_file_id")
                            continue
                        fid = (st.st_dev, st.st_ino) if st.st_ino else path
                        if fid in seen:
                            continue
                        seen.add(fid)
                        sizes[role] += st.st_size
                        bucket = breakdown.setdefault(version, {}).setdefault(
                            category, {"bytes": 0, "files": 0, "largest": 0})
                        bucket["bytes"] += st.st_size
                        bucket["files"] += 1
                        bucket["largest"] = max(bucket["largest"], st.st_size)
                    else:
                        sizes.reasons.add("special_file")
        except (OSError, ValueError):
            sizes.reasons.add("unreadable")
    return finish("deadline" if monotonic() > deadline else None)


def _usage(folders):
    """Preserve the two-value accounting interface."""
    sizes, partial, _ = _scan(folders)
    return sizes, partial


def _groups(folders, breakdown):
    # Only expose validated job names. Bound response size even for fabricated trees.
    current = folders["workspace"].name if "project" in folders else None
    others = sorted(
        (name for name in breakdown if name not in (None, current)),
        key=lambda name: (-sum(item["bytes"] for item in breakdown[name].values()), name),
    )
    names = ([None] if current else []) + [current] + others[:32]
    return [{"job": name, "current": name == current, "categories": breakdown.get(name, {})}
            for name in names], len(others[32:])


def _explore(path):
    os.startfile(str(path), "explore")


def handle(handler, data):
    server = handler.server
    key = data.get("workspace")
    ws = server.workspaces.get(key) if isinstance(key, str) else None
    if (not ws or ws.kind != "project" or ws.read_only or hasattr(ws, "sandbox_names")
            or server.retiring.is_set()):
        handler.json({"error": "storage_unavailable"}, 403)
        return
    try:
        if data == {"workspace": key, "action": "describe"}:
            folders = _folders(server, ws)
            rows = [{"id": role, "path": str(path), "revision": _revision(server, ws, path)}
                    for role, path in folders.items()]
            sizes, partial, breakdown = _scan(folders)
            groups, omitted = _groups(folders, breakdown)
            recordings = None
            recordings_issue = None
            if key in getattr(server.browser_projects, "dubforge", {}):
                from .dubforge_import import _map

                try:
                    totals = _map(server.browser_projects, ws)["summary"]
                    recordings = {k: totals[k] for k in ("bytes", "files", "linked")}
                except (KeyError, OSError, TypeError, ValueError):
                    # An unreadable map does not invalidate the project folders.
                    recordings_issue = "summary_unavailable"
            if (_folders(server, ws) != folders or server.retiring.is_set()
                    or any(row["revision"] != _revision(server, ws, folders[row["id"]]) for row in rows)):
                raise ValueError("Folders changed")
            handler.json({"folders": rows, "bytes": sizes, "partial": partial,
                          "partial_reasons": sorted(sizes.reasons),
                          "recordings": recordings, "recordings_issue": recordings_issue,
                          "groups": groups, "omitted_jobs": omitted,
                          "can_open": os.name == "nt"})
            return
        if data.get("action") in ("snapshot","recover","history"):
            from .project_snapshots import snapshot, recover
            from .disc_session import choose
            folder = _folders(server,ws).get("project")
            if not folder or data.get("revision") != _revision(server,ws,folder):
                raise ValueError
            if data["action"] == "history":
                from .project_snapshots import history
                handler.json({"history":history(folder)})
            elif data["action"] == "snapshot":
                handler.json(snapshot(folder))
            else:
                parent = choose("folder")
                if not parent:
                    return handler.json({"cancelled":True})
                if data["revision"] != _revision(server,ws,folder) or server.retiring.is_set():
                    raise ValueError
                handler.json(recover(folder,data.get("pin"),parent))
            return
        if (data.get("action") != "open" or set(data) != {"action", "workspace", "folder", "revision"}
                or not isinstance(data["folder"], str) or os.name != "nt"):
            raise ValueError("Invalid request")
        path = _folders(server, ws).get(data["folder"])
        if not path or data["revision"] != _revision(server, ws, path) or server.retiring.is_set():
            raise ValueError("Refresh required")
        _explore(path)
    except (ValueError, OSError, NotImplementedError):
        handler.json({"error": "storage_unavailable"}, 409)
        return
    handler.json({"opened": data["folder"]})
