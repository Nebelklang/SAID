"""Registry and neutral result shape for project source readers.

A project source is a project file written by an audio or video workstation. A reader lists which audio and
video files that project references and where they sit on its timeline. Readers only parse the project file
and look up whether a referenced file exists. They never open media, write files or talk to a workstation.
No reader is needed for any other SAID function.
"""
import importlib
from importlib.metadata import entry_points
import math
import ntpath
import os
from pathlib import Path
import re
import stat
import sys

SCHEMA = "said.project.sources.v1"
SUMMARY_SCHEMA = "said.project.sources.summary.v1"
PLUGIN_GROUP = "said.project_sources"
DEFAULT_MAX_BYTES = 256 * 1024 * 1024
MAX_ROWS = 200000
ROLES = ("audio", "video", "other")
VIDEO_SUFFIXES = frozenset((".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mpg", ".mpeg", ".wmv", ".mxf",
                            ".ts", ".m2ts", ".flv", ".ogv", ".bik", ".bk2", ".usm"))
AUDIO_SUFFIXES = frozenset((".wav", ".flac", ".mp3", ".ogg", ".opus", ".m4a", ".aac", ".aif", ".aiff", ".wv",
                            ".wma", ".w64", ".bwf", ".caf", ".ac3"))
MEDIA_FIELDS = ("role", "path_name", "reference", "exists", "bytes", "duration", "track", "track_index", "lane",
                "label", "position", "length", "source_offset", "take_name", "take", "active", "sequence", "source_index")
TRACK_FIELDS = ("index", "name", "group", "items", "lanes")
UNRESOLVED_FIELDS = ("reason", "track", "label", "position", "detail")
_ABSOLUTE = re.compile(r"[A-Za-z]:|[\\/]")
_SEPARATORS = re.compile(r"[\\/]")
_WINDOWS_LOCAL_DRIVES = frozenset((2, 3, 5, 6))
_WINDOWS_REMOTE_DRIVE = 4


def _windows_drive_type(root):
    # The Win32 query takes a drive root with a trailing backslash, not a media path.
    import ctypes

    try:
        query = ctypes.windll.kernel32.GetDriveTypeW
        query.argtypes = [ctypes.c_wchar_p]
        query.restype = ctypes.c_uint
        return query(root)
    except (AttributeError, OSError):
        return 0


def base_name(text):
    """The last path component, whichever separator the writing system used."""
    return _SEPARATORS.split(str(text).rstrip("\\/"))[-1]


def role_of(name, hint=None):
    suffix = os.path.splitext(str(name))[1].lower()
    if suffix in VIDEO_SUFFIXES:
        return "video"
    if suffix in AUDIO_SUFFIXES:
        return "audio"
    return hint if hint in ROLES else "other"


def seconds(value, default=None):
    """A finite number of seconds, or the default for anything else a project file may contain."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return round(number, 6) if math.isfinite(number) else default


class Context:
    """What a reader may use: the project bytes and a lookup that never returns a location."""

    def __init__(self, path, max_bytes):
        self.path = Path(path)
        self.reference_base = self.path.parent
        self.max_bytes = max_bytes
        self._seen = {}
        self._source_ids = {}
        self._drive_types = {}

    def read_bytes(self):
        try:
            size = self.path.stat().st_size
            if size > self.max_bytes:
                raise ValueError("Project file is too large to read: " + self.path.name)
            with self.path.open("rb") as handle:
                data = handle.read(self.max_bytes + 1)
        except OSError as error:
            raise ValueError("Project file cannot be read: " + self.path.name + " (" + type(error).__name__ + ")") from None
        if len(data) > self.max_bytes:
            raise ValueError("Project file is too large to read: " + self.path.name)
        return data

    def reference(self, raw):
        """File name, kind of reference and presence of one referenced file. Network locations are not contacted."""
        if not isinstance(raw, str) or not raw.strip():
            return None
        if raw in self._seen:
            return dict(self._seen[raw])
        absolute = _ABSOLUTE.match(raw) is not None
        row = {"path_name": base_name(raw), "reference": "absolute" if absolute else "relative",
               "exists": None, "bytes": None}
        target = raw if absolute else (
            os.path.join(str(self.reference_base), raw.replace("\\", os.sep))
            if self.reference_base is not None else None
        )
        if target:
            network, lookup = self._reference_access(target, absolute=absolute)
            if network:
                row["reference"] = "network"
            elif lookup:
                try:
                    found = os.stat(lookup)
                    regular = stat.S_ISREG(found.st_mode)
                    row.update(exists=regular, bytes=found.st_size if regular else None)
                except (FileNotFoundError, NotADirectoryError):
                    row["exists"] = False
                except (OSError, ValueError):
                    pass
        key = (target is None, os.path.normcase(os.path.normpath(target or raw)))
        row["_source_id"] = self._source_ids.setdefault(key, len(self._source_ids) + 1)
        self._seen[raw] = row
        return dict(row)

    def _reference_access(self, target, *, absolute):
        if target.startswith(("\\\\", "//")):
            return True, None
        if os.name != "nt":
            if absolute and (ntpath.splitdrive(target)[0] or target.startswith("\\")):
                return False, None  # a Windows location on another host
            return False, target
        if not absolute:
            target = ntpath.abspath(target)
        drive, rest = ntpath.splitdrive(target)
        if not drive or not rest.startswith(("\\", "/")):
            return False, None  # a drive-relative or current-drive reference
        root = drive.upper() + "\\"
        if root not in self._drive_types:
            self._drive_types[root] = _windows_drive_type(root)
        kind = self._drive_types[root]
        return kind == _WINDOWS_REMOTE_DRIVE, target if kind in _WINDOWS_LOCAL_DRIVES else None


def _discover():
    found = {}
    try:
        points = list(entry_points(group=PLUGIN_GROUP))
    except Exception as error:
        print("said: project source lookup failed: " + type(error).__name__, file=sys.stderr)
        return found
    for point in points:
        try:
            value = point.load()
            row = value() if callable(value) else value
            suffixes = [str(suffix).lower() for suffix in row["suffixes"]]
            if not isinstance(row["id"], str) or not row["id"] or row["id"] in found:
                continue
            if not callable(row.get("read")) and not isinstance(row.get("implementation"), str):
                continue
            found[row["id"]] = {**row, "title": str(row.get("title") or row["id"]), "suffixes": suffixes}
        except Exception as error:  # one broken extension is skipped; the others still work
            print("said: project source reader skipped: " + type(error).__name__, file=sys.stderr)
    return found


def listing():
    return [{"id": reader_id, "title": row["title"], "suffixes": list(row["suffixes"]), "builtin": False}
            for reader_id, row in sorted(_discover().items())]


def _select(path, reader):
    registry = _discover()
    if reader is not None:
        if reader not in registry:
            raise ValueError("Unknown project source reader: " + str(reader) + " (known: " + ", ".join(sorted(registry)) + ")")
        return registry[reader]
    suffix = path.suffix.lower()
    matches = sorted(reader_id for reader_id, row in registry.items() if suffix in row["suffixes"])
    if len(matches) == 1:
        return registry[matches[0]]
    if matches:
        raise ValueError("Multiple project source readers for '" + suffix + "' files. Use --reader with one of: "
                         + ", ".join(matches))
    if not registry:
        raise ValueError("No project source readers installed")
    known = sorted({suffix for row in registry.values() for suffix in row["suffixes"]})
    raise ValueError("No project source reader for '" + suffix + "' files (known: " + ", ".join(known) + ")")


def _text(value):
    """Names are kept; a value that is itself an absolute location is reduced to its last component."""
    if value is None:
        return None
    text = str(value).replace("\x00", "")
    return base_name(text) if _ABSOLUTE.match(text) else text


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _media_row(raw):
    name = base_name(raw.get("path_name") or "")
    reference = raw.get("reference")
    exists = raw.get("exists")
    return {
        "role": raw.get("role") if raw.get("role") in ROLES else role_of(name),
        "path_name": name.replace("\x00", ""),
        "reference": reference if reference in ("relative", "absolute", "network") else "relative",
        "exists": exists if isinstance(exists, bool) else None,
        "bytes": _count(raw.get("bytes")),
        "duration": seconds(raw.get("duration")),
        "track": _text(raw.get("track")),
        "track_index": _count(raw.get("track_index")),
        "lane": _text(raw.get("lane")),
        "label": _text(raw.get("label")),
        "position": seconds(raw.get("position")),
        "length": seconds(raw.get("length")),
        "source_offset": seconds(raw.get("source_offset")),
        "take_name": _text(raw.get("take_name")),
        "take": _count(raw.get("take")) or 0,
        "active": raw.get("active") is not False,
        "sequence": _text(raw.get("sequence")),
    }


def inventory(path, *, reader=None, max_bytes=DEFAULT_MAX_BYTES):
    """Read one project file and return what it references. Output holds file names, never locations."""
    path = Path(path)
    descriptor = _select(path, reader)
    if not path.is_file():
        raise ValueError("Project file not found: " + path.name)
    context = Context(path, max_bytes)
    read = descriptor.get("read")
    if not callable(read):
        try:
            read = importlib.import_module(descriptor["implementation"]).read
        except (ImportError, AttributeError) as error:
            raise ValueError("Project source reader '" + descriptor["id"] + "' cannot be loaded ("
                             + type(error).__name__ + ")") from None
        if not callable(read):
            raise ValueError("Project source reader '" + descriptor["id"] + "' has no callable reader")
    try:
        raw = read(path, context)
    except OSError as error:
        raise ValueError("Project file cannot be read: " + path.name + " (" + type(error).__name__ + ")") from None
    rows = [row for row in raw.get("media", ()) if isinstance(row, dict) and row.get("path_name")]
    if len(rows) > MAX_ROWS:
        raise ValueError("Project file references too many media rows: " + path.name)
    media, sources_by_name = [], {}
    for original in rows:
        row = _media_row(original)
        key = (row["path_name"], row["reference"])
        identity = _count(original.get("_source_id"))
        indexes = sources_by_name.setdefault(key, {})
        index = indexes.setdefault(identity, len(indexes) + 1)
        media.append((row, indexes, index))
    for row, indexes, index in media:
        if len(indexes) > 1:
            row["source_index"] = index
    project = {key: _text(value) if isinstance(value, str) else value
               for key, value in dict(raw.get("project") or {}).items()
               if isinstance(value, (str, int, float, bool)) or value is None}
    project = {"kind": project.pop("kind", None) or descriptor["id"], "name": path.name,
               "truncated": project.pop("truncated", False) is True,
               **{key: value for key, value in project.items() if key != "name"}}
    tracks = []
    for index, row in enumerate(row for row in raw.get("tracks", ()) if isinstance(row, dict)):
        lanes = row.get("lanes")
        tracks.append({"index": index, "name": _text(row.get("name")) or "", "group": _text(row.get("group")),
                       "items": _count(row.get("items")) or 0,
                       "lanes": [_text(lane) or "" for lane in lanes] if isinstance(lanes, (list, tuple)) else []})
    unresolved = [{"reason": str(row.get("reason") or "unknown"), "track": _text(row.get("track")),
                   "label": _text(row.get("label")), "position": seconds(row.get("position")),
                   "detail": _text(row.get("detail"))}
                  for row in raw.get("unresolved", ()) if isinstance(row, dict)]
    return {"schema": SCHEMA, "project": project, "media": [row for row, _, _ in media], "tracks": tracks, "unresolved": unresolved}


def summary(result):
    """Counts and one row per referenced file, for a quick look before reading the full inventory."""
    files = {}
    for row in result["media"]:
        index = row.get("source_index")
        entry = files.setdefault((row["path_name"], row["reference"], index),
                                 {"path_name": row["path_name"], "role": row["role"], "exists": row["exists"], "uses": 0})
        if index is not None:
            entry["source_index"] = index
        entry["uses"] += 1
    listed = sorted(files.values(), key=lambda entry: (entry["path_name"].lower(), entry["path_name"]))
    counts = {"media": len(result["media"]), "files": len(listed),
              **{role: sum(1 for row in result["media"] if row["role"] == role) for role in ROLES},
              "missing": sum(1 for entry in listed if entry["exists"] is False),
              "tracks": len(result["tracks"]), "unresolved": len(result["unresolved"])}
    return {"schema": SUMMARY_SCHEMA, "project": result["project"], "counts": counts,
            "tracks": [{"name": track["name"], "items": track["items"]} for track in result["tracks"]],
            "files": listed}
