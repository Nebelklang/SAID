"""Work packages, takes and mod archives of a dub, kept in one work folder outside every game folder."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
from pathlib import Path

from said.core.provenance import hash_bytes, hash_file, require_sha256
from said.game import mod, package, plan
from said.game.mod import MAX_TAKE, is_linked as _linked

from .games import GameUnavailable

NAME = re.compile(r"[a-z0-9-]{1,80}")
LINE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
MAX_DOCUMENT = 16 * 1024 * 1024
GAME_FILE = "game.json"  # per game: its name and library entry, written when work data is first kept
KINDS_FILE = "library-kinds.json"  # at the work folder root: the user's application/game choices by folder name


def slug(chapter):
    return re.sub(r"[^a-z0-9]+", "-", chapter.lower()).strip("-")[:40].strip("-") or "chapter"


def package_name(chapter):
    return slug(chapter) + "-" + hashlib.sha256(chapter.encode("utf-8")).hexdigest()[:8]


class WorkFolder:
    def __init__(self, path):
        base = Path(path)
        if not base.is_dir():
            raise ValueError("The work folder must be an existing directory")
        self.root = base.resolve()
        self.guard = threading.Lock()
        self.locks = {}
        self.unity_lock = threading.Lock()
        self.unity_recent = {}

    def _path(self, *segments):
        """Join validated segments below the work folder; a link on the way is refused."""
        path = self.root
        for segment in segments:
            if not re.fullmatch(r"[A-Za-z0-9-]+", segment):
                raise KeyError(segment)
            path = path / segment
            if _linked(path):
                raise KeyError(segment)
        if path.exists() and not path.resolve().is_relative_to(self.root):
            raise KeyError(segments[-1])
        return path

    def remember(self, game_id, record):
        """Write the small identity file of a game once; an existing file is never replaced."""
        folder = self._path(game_id)
        target = folder / GAME_FILE
        if target.exists():
            return
        folder.mkdir(exist_ok=True)
        temporary = folder / (".tmp-" + GAME_FILE)
        temporary.write_text(json.dumps({"name": record["name"], "library_entry": record["library_entry"]},
                                        ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, target)

    def remembered(self):
        """`{game_id: {name, library_entry}}` of every readable identity file below the work folder."""
        found = {}
        for folder in sorted(self.root.iterdir()):
            file = folder / GAME_FILE
            if not re.fullmatch(r"[0-9a-f]{20}", folder.name) or _linked(folder) or _linked(file):
                continue
            try:
                if not file.is_file() or file.stat().st_size > 4096:
                    continue
                data = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            entry = data.get("library_entry") if isinstance(data, dict) else None
            name = data.get("name") if isinstance(data, dict) else None
            if isinstance(name, str) and name and (entry is None or isinstance(entry, str)):
                found[folder.name] = {"name": name, "library_entry": entry or None}
        return found

    def load_kinds(self):
        file = self.root / KINDS_FILE
        try:
            if _linked(file) or not file.is_file() or file.stat().st_size > MAX_DOCUMENT:
                return {}
            data = json.loads(file.read_text(encoding="utf-8"))
            kinds = data["kinds"]
            return {key: value for key, value in kinds.items() if isinstance(key, str) and value in ("application", "game")}
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            return {}

    def save_kinds(self, kinds):
        file = self.root / KINDS_FILE
        temporary = self.root / (".tmp-" + KINDS_FILE)
        try:
            temporary.write_text(json.dumps({"schema": "said.ui.library_kinds.v1", "kinds": kinds}, ensure_ascii=False,
                                            sort_keys=True), encoding="utf-8")
            os.replace(temporary, file)
        except OSError:  # the choice stays in memory
            try:
                temporary.unlink()
            except OSError:
                pass

    def _load(self, game_id, target, name):
        if not NAME.fullmatch(name) or not plan.TARGET.fullmatch(target):
            raise KeyError(name)
        folder = self._path(game_id, target, name)
        file = folder / "package.json"
        if not folder.is_dir() or _linked(file) or not file.is_file() or file.stat().st_size > MAX_DOCUMENT:
            raise KeyError(name)
        try:
            document = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            raise KeyError(name) from None
        if not isinstance(document, dict):
            raise KeyError(name)
        items = document.get("items")
        if (document.get("schema") != package.SCHEMA or document.get("target") != target or not isinstance(items, list)
                or not all(isinstance(item, dict) and isinstance(item.get("line"), str) for item in items)):
            raise KeyError(name)
        return folder, document

    @staticmethod
    def _found(folder):
        try:
            return mod.find_takes(folder)
        except OSError:
            return {}

    @staticmethod
    def _issue(item, files):
        try:
            issue = mod.delivery_issue(item, files)
        except ValueError:
            return "invalid_target"
        return "absent" if issue == "missing_take" else issue

    def _summary(self, folder, document, found):
        totals = document.get("totals") if isinstance(document.get("totals"), dict) else {}
        issues = [self._issue(item, found.get(item["line"], [])) for item in document["items"]]
        return {"chapter": document.get("chapter"), "name": folder.name, "items": len(document["items"]),
                "deliverable": totals.get("deliverable", 0), "unresolved": totals.get("unresolved", 0),
                "takes": sum(1 for item in document["items"] if len(found.get(item["line"], [])) == 1),
                "matching": issues.count(None), "conversion": issues.count("needs_conversion"),
                "multiple": issues.count("multiple"), "invalid_targets": issues.count("invalid_target")}

    def _row(self, folder, document, editor=None):
        unreal = any("unreal_base" in item for item in document["items"])
        key = "unreal_base" if unreal else "godot_base"
        bases = [item[key] for item in document["items"] if key in item]
        extra = {}
        if bases:
            from .overlay_group import groups
            try:
                count = len(groups(document, key))
            except ValueError:
                count = 0
            extra = {"format": "pak" if unreal else "pck", "mixed_base": not count, "base_count": count}
        elif editor:
            extra = {"format": "bundle", "editor": editor}
        suffix = "." + extra.get("format", "pk3")
        pattern = re.compile(re.escape(folder.name) + r"-[0-9a-f]{12}" + re.escape(suffix))
        archives = [{"name": path.name, "bytes": path.stat().st_size} for path in sorted(folder.parent.iterdir())
                    if pattern.fullmatch(path.name) and path.is_file() and not _linked(path)]
        if extra.get("base_count", 0) > 1:
            pattern = re.compile(re.escape(folder.name) + r"-[0-9a-f]{12}-mods")
            for path in sorted(folder.parent.iterdir()):
                if pattern.fullmatch(path.name) and not _linked(path) and path.is_dir():
                    files = [p for p in path.iterdir() if p.suffix == suffix and not _linked(p) and p.is_file()]
                    if files:
                        archives.append({"name": path.name, "bytes": sum(p.stat().st_size for p in files)})
        return {**self._summary(folder, document, self._found(folder)), "archives": archives, **extra}

    def listing(self, game_id, target, *, catalog=None):
        editor = catalog.unity_editor(game_id) if catalog else None
        try:
            folder = self._path(game_id, target)
        except KeyError:
            return []
        rows = []
        for path in sorted(folder.iterdir()) if folder.is_dir() else []:
            try:
                rows.append(self._row(*self._load(game_id, target, path.name), editor=editor))
            except (KeyError, OSError):
                continue
        return rows

    def export(self, catalog, game_id, target, mode, chapter):
        with self.guard:
            lock = self.locks.setdefault(game_id, threading.Lock())
        if not lock.acquire(blocking=False):
            raise GameUnavailable("gamePackageBusy")
        created = None
        try:
            catalog.require_available(game_id)
            try:
                root, document, plan_document = catalog.plan_snapshot(game_id, target, mode)
                game = catalog.games[game_id]
                self.remember(game_id, {"name": game.name, "library_entry": game.entry})
                folder = self._path(game_id, target)
                name = package_name(chapter)
                out = folder / name
                if os.path.lexists(out):
                    raise GameUnavailable("gamePackageExists")
                folder.mkdir(parents=True, exist_ok=True)
                self._path(game_id, target)
                created = out
                package.export(root, document, plan_document, out,
                               chapter=chapter, auto_install=False)
                return self._row(*self._load(game_id, target, name), editor=catalog.unity_editor(game_id))
            except (ValueError, OSError, KeyError):
                if created is not None and created.is_dir():
                    shutil.rmtree(created, ignore_errors=True)
                raise GameUnavailable("gamePackageUnavailable") from None
        finally:
            lock.release()

    def _unity_archive(self, catalog, game_id, folder, mapping, temporary, preview, revision):
        from said.game import unity_bundle

        if catalog is None or not (preview or revision):
            raise GameUnavailable("gameArchiveChanged")
        try:
            raw = mapping.encode("utf-8")
            version = catalog.unity_editor(game_id, verify=True)
            if not version:
                raise GameUnavailable("gameUnityVersion")
            review = unity_bundle.preview_bundle(folder, raw)
            if review["editor"] != version:
                raise GameUnavailable("gameUnityVersion")
        except (OSError, ValueError):
            raise GameUnavailable("gameUnityMap" if preview else "gameArchiveChanged") from None
        if preview:
            return review
        if revision != review["revision"]:
            raise GameUnavailable("gameArchiveChanged")
        previous = self.unity_recent.get(folder)
        if previous and previous[0] == revision:
            _, digest, receipt = previous
            path = folder.parent / receipt["name"]
            if os.path.lexists(path):
                if _linked(path) or not path.is_file() or hash_file(path) != digest:
                    raise GameUnavailable("gameArchiveChanged")
                return {**receipt, "reused": True}
        return unity_bundle.build_bundle(folder, raw, temporary, expected_revision=revision)

    def archive(self, game_id, target, name, *, preview=False, revision=None, catalog=None, unity_map=None, adapt_wav=False):
        folder, document = self._load(game_id, target, name)
        is_pck = any("godot_base" in item for item in document["items"])
        unity = unity_map is not None
        is_pak = any("unreal_base" in item for item in document["items"])
        if adapt_wav and not (is_pck or is_pak):
            raise GameUnavailable("gameArchiveUnavailable")
        if is_pck and is_pak:
            raise GameUnavailable("gameArchiveUnavailable")
        if unity and (is_pck or is_pak):
            raise GameUnavailable("gameUnityMap")
        suffix = ".pak" if is_pak else ".pck" if is_pck else ".bundle" if unity else ".pk3"
        temporary = folder.parent / (".tmp-" + secrets.token_hex(8) + suffix)
        if unity and not self.unity_lock.acquire(blocking=False):
            raise GameUnavailable("gamePackageBusy")
        try:
            try:
                if unity:
                    result = self._unity_archive(catalog, game_id, folder, unity_map, temporary, preview, revision)
                    if preview or result.get("reused"):
                        return result
                elif is_pck or is_pak:
                    from said.game import godot_overlay, unreal_overlay
                    writer = unreal_overlay if is_pak else godot_overlay
                    if adapt_wav:
                        from functools import partial
                        from types import SimpleNamespace
                        writer = SimpleNamespace(**{key: partial(getattr(writer, key), adapt_wav=True)
                                                    for key in ("build_overlay", "preview_overlay", "replay_overlay")})
                    if catalog is None or not (preview or revision):
                        raise GameUnavailable("gameArchiveChanged")
                    from . import overlay_group
                    grouped = overlay_group.groups(document, "unreal_base" if is_pak else "godot_base")
                    try:
                        if len(grouped) > 1:
                            return overlay_group.export(catalog, game_id, folder, document, grouped, writer,
                                                        is_pak, preview, revision)
                        original = catalog.overlay_source(game_id, document, unreal=is_pak)
                        if preview:
                            return writer.preview_overlay(folder, original)
                        existing = overlay_group.existing_single(folder, original, writer, suffix, revision)
                        if existing:
                            return existing
                        result = writer.build_overlay(folder, original, temporary, expected_revision=revision)
                    except mod.WaveMismatch:
                        raise GameUnavailable("gameWaveMismatch") from None
                    except unreal_overlay.CompanionArchive:
                        raise GameUnavailable("gameUnrealCompanion") from None
                else:
                    if preview:
                        return mod.preview_archive(folder)
                    result = mod.build_archive(folder, temporary, expected_revision=revision)
                    if revision is not None and mod.preview_archive(folder)["revision"] != revision:
                        raise mod.ArchiveChanged("Package changed during build")
            except mod.ArchiveChanged:
                raise GameUnavailable("gameArchiveChanged") from None
            except (ValueError, OSError):
                if unity:
                    raise GameUnavailable("gameUnityBuild") from None
                if is_pck or is_pak:
                    failure = "gameUnrealUnavailable" if is_pak else "gameGodotUnavailable"
                    raise GameUnavailable("gameArchiveChanged" if revision else failure) from None
                raise GameUnavailable("gameArchiveUnavailable") from None
            final = folder.parent / (name + "-" + result["sha256"][:12] + suffix)
            try:
                mod.publish_new(temporary, final)
            except FileExistsError:
                try:
                    if _linked(final) or not final.is_file() or hash_file(final) != result["sha256"]:
                        raise ValueError("Existing game archive differs")
                except (OSError, ValueError):
                    raise GameUnavailable("gameArchiveUnavailable") from None
            except OSError:
                raise GameUnavailable("gameArchiveUnavailable") from None
            if unity:
                receipt = {"name": final.name, "bytes": result["bytes"], "members": result["members"],
                           "pcm16_exact": result["pcm16_exact"], "runtime_overlay": result["runtime_overlay"]}
                self.unity_recent[folder] = (revision, result["sha256"], receipt)
                return receipt
            return {"name": final.name, "bytes": result["bytes"], "members": result["members"],
                    "skipped": result["skipped"]}
        finally:
            if unity:
                self.unity_lock.release()
            if temporary.exists():
                temporary.unlink()

    def takes(self, game_id, target, name):
        return self.take_listing(game_id, target, name)["takes"]

    def take_listing(self, game_id, target, name):
        folder, document = self._load(game_id, target, name)
        found = self._found(folder)
        rows = []
        for item in document["items"]:
            files = found.get(item["line"], [])
            issue = self._issue(item, files)
            data = None
            if len(files) == 1:
                try:
                    data, _ = self._read_take(files[0])
                except (OSError, ValueError):
                    pass
            rows.append({"line": item["line"], "speaker": item.get("speaker"),
                         "text": item.get("text_target") or item.get("text_source") or "",
                         "method": item.get("method"), "present": data is not None,
                         "issue": "invalid" if issue is None and data is None else issue,
                         "required_extension": mod.required_extension(item) if issue == "needs_conversion" else None,
                         "bytes": len(data) if data is not None else 0,
                         "sha256": hash_bytes(data) if data is not None else None})
        return {"takes": rows, "summary": self._summary(folder, document, found)}

    @staticmethod
    def _read_take(path):
        return mod.read_take(path, max_bytes=MAX_TAKE)

    def take_audio(self, game_id, target, name, line, *, expected_sha256=None):
        if not LINE.fullmatch(line):
            raise KeyError(line)
        folder, document = self._load(game_id, target, name)
        if not any(item["line"] == line for item in document["items"]):
            raise KeyError(line)
        files = self._found(folder).get(line, [])
        if not files:
            raise KeyError(line)
        try:
            if len(files) > 1:
                raise ValueError("Ambiguous take")
            data, media = self._read_take(files[0])
            if expected_sha256 is not None:
                require_sha256(hash_bytes(data), expected_sha256, subject="Take audio")
        except (OSError, ValueError):
            raise GameUnavailable("gameAudioUnavailable") from None
        return data, media
