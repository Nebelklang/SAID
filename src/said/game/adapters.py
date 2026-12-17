"""Registry of optional container adapters; heavy libraries load only when an adapter is required."""
import hashlib
import importlib
import os
import re
import subprocess
import sys
from importlib import metadata
from importlib.metadata import entry_points
from importlib.util import find_spec
from pathlib import Path

PLUGIN_GROUP = "said.game_adapters"
FIELDS = ("id", "title", "requirement", "module")
SCHEMA = "said.game.assets.v1"
KINDS = ("text", "audio")
UNREAD = (".oaf", ".bnk", ".pck", ".resources", ".pak", ".ucas", ".utoc", ".uasset", ".vpk", ".wad", ".bsa",
          ".ba2", ".arc", ".rpf", ".awc", ".fsb", ".xwb", ".bundle", ".img", ".big", ".cpk",
          ".ttarch", ".ttarch2", ".vox", ".aud", ".langdb", ".landb", ".dlog", ".dlg", ".d3dtx", ".anm", ".chore")
UNREAD_LIMIT = 12
DEFAULT_MAX_FILES = 50000
HARD_FILE_LIMIT = 500000
REPARSE = 0x400
NO_AUTO_INSTALL = "SAID_NO_AUTO_INSTALL"
BUILTIN = {
    "godot": {"id": "godot", "title": "Godot PCK raw audio (full SDK)", "extra": None, "requirement": None,
              "module": "game_dubbing_pipeline", "implementation": "said.game.godot_overlay", "version": "1",
              "containers": ["godot_pck"], "kinds": ["audio"]},
    "unity": {"id": "unity", "title": "Unity assets", "extra": "unity", "requirement": "UnityPy>=1.25,<2",
              "module": "UnityPy", "implementation": "said.game.unity",
              "containers": ["unity_bundle", "unity_serialized"], "kinds": ["text", "audio"]},
    "zip": {"id": "zip", "title": "Zip archives (pk3, pk4, zip, pak)", "extra": None, "requirement": None,
            "module": None, "implementation": "said.game.zip_assets", "version": "1",
            "containers": ["zip"], "kinds": ["text", "audio"]},
    "idresources": {"id": "idresources", "title": "id-style resource containers (.resources)", "extra": None,
                    "requirement": None, "module": None, "implementation": "said.game.idresources_assets",
                    "version": "1", "containers": ["idresources"], "kinds": ["text", "audio"]},
    "unrealpak": {"id": "unrealpak", "title": "Unreal package files (.pak)", "extra": None, "requirement": None,
                  "module": None, "implementation": "said.game.unrealpak_assets", "version": "1",
                  "containers": ["unrealpak"], "kinds": ["text", "audio"]},
    "oaf": {"id": "oaf", "title": "String tables in .oaf archives", "extra": None, "requirement": None,
            "module": None, "implementation": "said.game.oaf_assets", "version": "1",
            "containers": ["oaf"], "kinds": ["text"]},
    "wwise": {"id": "wwise", "title": "Wwise sound banks (.bnk)", "extra": None, "requirement": None,
              "module": None, "implementation": "said.game.wwise_assets", "version": "1",
              "containers": ["wwise_bank"], "kinds": ["audio"]},
    "telltale": {"id": "telltale", "title": "Telltale audio and language databases",
                 "extra": "telltale", "requirement": "cryptography", "module": "cryptography",
                 "implementation": "said.game.telltale_assets", "version": "1",
                 "containers": ["ttarch", "ttarch2"], "kinds": ["text", "audio"]},
    "files": {"id": "files", "title": "Loose audio and text files in folders", "extra": None, "requirement": None,
              "module": None, "implementation": "said.game.loose_assets", "version": "1",
              "containers": [], "kinds": ["text", "audio"]},
}
_ATTEMPTED = set()


_PLUGINS = {"source": None, "found": None}


def _plugins():
    """Extensions installed next to the SDK. Listing them walks every installed package, so it happens once."""
    if _PLUGINS["source"] is entry_points and _PLUGINS["found"] is not None:
        return dict(_PLUGINS["found"])
    found = _discover()
    _PLUGINS.update(source=entry_points, found=dict(found))
    return found


def _discover():
    found = {}
    try:
        points = list(entry_points(group=PLUGIN_GROUP))
    except Exception as error:  # a broken package index must not stop the built-in readers
        print("said: extension lookup failed: " + type(error).__name__, file=sys.stderr)
        return found
    for point in points:
        try:
            value = point.load()
            row = value() if callable(value) else value
            descriptor = {"extra": None, "implementation": None, "containers": [], "kinds": [], **row}
            if not all(isinstance(descriptor[key], str) and descriptor[key] for key in FIELDS):
                continue
            if descriptor["id"] in BUILTIN or descriptor["id"] in found:
                continue
            found[descriptor["id"]] = descriptor
        except Exception as error:  # one broken extension is skipped; the others and the built-in ones still work
            print("said: extension skipped: " + type(error).__name__, file=sys.stderr)
            continue
    return found


def _registry():
    return {**_plugins(), **BUILTIN}


def _descriptor(adapter_id):
    registry = _registry()
    if adapter_id not in registry:
        raise ValueError("Unknown game adapter: " + str(adapter_id) + " (known: " + ", ".join(sorted(registry)) + ")")
    return registry[adapter_id]


def _command(descriptor):
    if not descriptor["requirement"]:
        return None
    target = "said-localization[" + descriptor["extra"] + "]" if descriptor.get("extra") else descriptor["requirement"]
    return 'pip install "' + target + '"'


def _available(descriptor):
    if not descriptor["module"]:
        return True
    try:
        return find_spec(descriptor["module"]) is not None
    except (ImportError, ValueError):
        return False


def _version(descriptor):
    if not descriptor["requirement"]:
        return descriptor.get("version")
    name = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", descriptor["requirement"]).group(1)
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def version(adapter_id):
    descriptor = _descriptor(adapter_id)
    return _version(descriptor) if _available(descriptor) else None


def listing(*, capabilities=False):
    rows = []
    for adapter_id, descriptor in sorted(_registry().items()):
        available = _available(descriptor)
        rows.append({"id": adapter_id, "title": descriptor["title"], "extra": descriptor.get("extra"),
                     "requirement": descriptor["requirement"], "available": available,
                     "version": _version(descriptor) if available else None, "install": _command(descriptor)})
        if capabilities and adapter_id in BUILTIN:
            # Inventory is not extraction. Keep the extension policy with each reader.
            raw = []
            if adapter_id in {"zip", "files", "idresources", "unrealpak", "godot"}:
                reader = _implementation(descriptor)
                raw = sorted(reader.AUDIO - getattr(reader, "UNPLAYABLE", set()))
            rows[-1]["capabilities"] = {
                "schema": "said.game.capabilities.v1",
                "inventory": list(descriptor["kinds"]), "raw_audio": raw,
                "write_new": {"zip": ["zip", "pk3"], "godot": ["pck"], "unrealpak": ["pak"]}.get(adapter_id, []) if available else [],
                "archive_roundtrip": "unverified", "runtime_overlay": "unverified",
                "specification": "https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT"
                if adapter_id == "zip" else None,
            }
            if adapter_id=="telltale":
                rows[-1]["capabilities"]["decoded_audio"]=[".aud",".vox"]
    return rows


def install(adapter_id):
    descriptor = _descriptor(adapter_id)
    if not descriptor["requirement"]:
        raise ValueError("Game adapter '" + adapter_id + "' is built in and needs no installation")
    done = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                           descriptor["requirement"]], check=False, stdout=sys.stderr)
    importlib.invalidate_caches()
    return {"id": adapter_id, "returncode": done.returncode, "available": _available(descriptor)}


class ReaderMissing(ValueError):
    """An optional reader is needed for this game and is not installed; `adapter_id` names it."""

    def __init__(self, message, adapter_id):
        super().__init__(message)
        self.adapter_id = adapter_id


def require(adapter_id):
    descriptor = _descriptor(adapter_id)
    if adapter_id == "godot":
        if not _available(descriptor):
            raise ReaderMissing("Godot PCK needs the full SAID installation", adapter_id)
        return importlib.import_module(descriptor["module"])
    message = ("Game adapter '" + adapter_id + "' needs " + descriptor["requirement"] + ". Install it with: "
               + _command(descriptor))
    if not _available(descriptor):
        raise ReaderMissing(message, adapter_id)
    try:
        return importlib.import_module(descriptor["module"])
    except ImportError as error:
        raise ValueError(message) from error


def _implementation(descriptor):
    return importlib.import_module(descriptor["implementation"])


def _auto_install_enabled(auto_install):
    if auto_install is not None:
        return bool(auto_install)
    return not os.environ.get(NO_AUTO_INSTALL)


def _plain():
    from said.game import loose_assets
    return frozenset(loose_assets.AUDIO | loose_assets.TEXT)


PLAIN = _plain()


def _walk(base, adapters_by_id, max_files):
    """One pass over the install; each file goes to the first adapter that claims it. Links are never followed."""
    routed = {adapter_id: [] for adapter_id in adapters_by_id}
    seen = skipped = 0
    unread = {}
    stopped = False
    stack = [""]
    while stack and not stopped:
        rel_dir = stack.pop()
        try:
            with os.scandir(base / rel_dir if rel_dir else base) as handle:
                entries = sorted(handle, key=lambda item: item.name)
        except OSError:
            skipped += 1
            continue
        subdirs = []
        for entry in entries:
            rel = rel_dir + "/" + entry.name if rel_dir else entry.name
            try:
                info = entry.stat(follow_symlinks=False)
                if entry.is_symlink() or getattr(info, "st_file_attributes", 0) & REPARSE:
                    skipped += 1
                    continue
                if entry.is_dir(follow_symlinks=False):
                    subdirs.append(rel)
                    continue
            except OSError:
                skipped += 1
                continue
            if seen >= max_files:
                stopped = True
                break
            seen += 1
            ext = os.path.splitext(entry.name)[1].lower()
            head = b""
            if ext not in PLAIN:  # plain audio and text files are claimed by name; only other files are sniffed
                try:
                    with open(entry.path, "rb") as stream:
                        head = stream.read(16)
                except OSError:
                    skipped += 1
                    continue
            for adapter_id, module in adapters_by_id.items():
                if module.claims(rel, head):
                    routed[adapter_id].append(rel)
                    break
            else:
                if ext in UNREAD:
                    row = unread.setdefault(ext, [0, 0])
                    row[0] += 1
                    row[1] += info.st_size
        stack.extend(reversed(subdirs))
    return routed, skipped, not stopped, unread, seen


def _run(root, kinds, max_files, want, auto_install):
    base = Path(root).resolve()
    if not base.is_dir():
        raise ValueError("Game root is not a directory")
    kinds = tuple(kinds)
    if not set(kinds) <= set(KINDS):
        raise ValueError("Unknown asset kind; use text or audio")
    # Containers are claimed first; loose files come last.
    registry = {key: row for key, row in sorted(_registry().items(), key=lambda item: (item[0] == "files", item[0]))
                if row.get("implementation")}
    modules = {key: _implementation(row) for key, row in registry.items()}
    if want is not None:
        max_files = max(max_files, HARD_FILE_LIMIT)  # an id lookup keeps walking past the listing cap
    routed, unreadable, complete, unread, seen = _walk(base, modules, max_files)
    records, texts, used, skipped_adapters, installed = [], {}, [], [], []
    for adapter_id, files in routed.items():
        if not files:
            continue
        descriptor = registry[adapter_id]
        if not _available(descriptor):
            reason = "missing_library"
            if not descriptor["requirement"] or not _auto_install_enabled(auto_install):
                reason = "auto_install_disabled"
            elif adapter_id in _ATTEMPTED:
                reason = "install_already_attempted"
            else:
                _ATTEMPTED.add(adapter_id)
                try:
                    done = install(adapter_id)
                except Exception:
                    done = {"available": False}
                if done.get("available") and _available(descriptor):
                    installed.append(adapter_id)
                else:
                    reason = "install_failed"
            if adapter_id not in installed:
                skipped_adapters.append({"id": adapter_id, "reason": reason, "install": _command(descriptor),
                                         "containers": len(files)})
                continue
        used.append({"id": adapter_id, "version": _version(descriptor)})
        if getattr(modules[adapter_id], "COUNTS_UNREAD", False):
            # Containers that hold members without a reader add them to the unread rows (by member extension).
            found, found_texts, bad = modules[adapter_id].scan(base, files, kinds, want, unread=unread)
        else:
            found, found_texts, bad = modules[adapter_id].scan(base, files, kinds, want)
        records.extend(found)
        texts.update(found_texts)
        unreadable += bad
        if want is not None and found:
            break
    if skipped_adapters and not used:
        require(skipped_adapters[0]["id"])
    unread = [{"extension": ext, "files": row[0], "bytes": row[1]} for ext, row in unread.items()]
    unread.sort(key=lambda row: (-row["bytes"], row["extension"]))
    unread = unread[:UNREAD_LIMIT]
    records.sort(key=lambda row: (row["container"], row["kind"], row.get("path_id", 0), row.get("member", "")))
    return {"schema": SCHEMA, "adapters": used, "complete": complete and unreadable == 0 and not skipped_adapters,
            "unreadable": unreadable, "unread": unread, "files_seen": seen,
            "truncated": None if complete else {"files_listed": seen, "max_files": max_files}, "skipped_adapters": skipped_adapters, "auto_installed": installed,
            "assets": records}, texts


def assets(root, *, kinds=KINDS, max_files=DEFAULT_MAX_FILES, auto_install=None):
    return _run(root, kinds, max_files, None, auto_install)[0]


def _direct(root, asset_id, record, kind):
    """The adapter module for a record from an earlier listing, after checks on its id, adapter and paths."""
    base = Path(root).resolve()
    if not isinstance(record, dict) or record.get("id") != asset_id or record.get("kind") != kind:
        raise ValueError("Record does not match the asset")
    adapter_id = record.get("adapter")
    _descriptor(adapter_id)
    if adapter_id == "files":
        path = record.get("path")
        if not isinstance(path, str) or not path or not (base / path).resolve().is_relative_to(base):
            raise ValueError("Path leaves the game folder")
    container = record.get("container")
    if container:
        if not isinstance(container, str) or not (base / container).resolve().is_relative_to(base):
            raise ValueError("Container leaves the game folder")
    return base, _implementation(_descriptor(adapter_id)), adapter_id


def read_text(root, asset_id, *, max_files=DEFAULT_MAX_FILES, auto_install=None, record=None):
    if record is not None:
        base, module, adapter_id = _direct(root, asset_id, record, "text")
        reader = getattr(module, "read_text", None)
        if reader is not None:
            return reader(base, record)
        if not _available(_descriptor(adapter_id)):
            require(adapter_id)
        found, texts, _ = module.scan(base, [record["container"]], KINDS, asset_id)
        if asset_id not in texts:
            raise ValueError("Unknown asset id")
        return texts[asset_id]
    result, texts = _run(root, KINDS, max_files, asset_id, auto_install)
    if not result["assets"]:
        raise ValueError("Unknown asset id")
    if asset_id not in texts:
        raise ValueError("Asset is not a text asset")
    return texts[asset_id]


def read_loose_text(root, record):
    """Text of one loose file record read in place; no new walk over the install (see read_text)."""
    if record.get("adapter") != "files" or record.get("kind") != "text":
        raise ValueError("Not a loose text asset")
    return importlib.import_module(BUILTIN["files"]["implementation"]).read_text(Path(root).resolve(), record)


def read_bytes(root, asset_id, *, max_bytes, auto_install=None, record=None):
    """Bytes and file name of one audio asset, read in memory; adapters without raw access refuse."""
    if record is not None:
        base, module, _ = _direct(root, asset_id, record, "audio")
    else:
        result = _run(root, ("audio",), DEFAULT_MAX_FILES, asset_id, auto_install)[0]
        if not result["assets"]:
            raise ValueError("Unknown asset id")
        record = result["assets"][0]
        base, module = Path(root).resolve(), _implementation(_descriptor(record["adapter"]))
    reader = getattr(module, "read_audio", None)
    if reader is None:
        raise ValueError("Audio export is not available for this adapter")
    return reader(base, record, max_bytes)


def write_text(root, asset_id, out, *, auto_install=None, record=None):
    """Write one text asset as UTF-8 outside the game folder; never overwrite."""
    target = Path(out).resolve()
    if target.is_relative_to(Path(root).resolve()):
        raise ValueError("Output must be outside the game folder")
    if target.exists():
        raise ValueError("Output file already exists")
    text = read_text(root, asset_id, auto_install=auto_install, record=record)
    data = text.encode("utf-8", errors="surrogateescape")
    with open(target, "xb") as handle:
        handle.write(data)
    return {"asset": asset_id, "out_sha256": hashlib.sha256(data).hexdigest(), "chars": len(text)}
