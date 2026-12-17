"""Explicit registration and bounded reads from project-owned paths."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from pathlib import Path

from said.core import bible
from said.core.packs import store_path
from said.core.provenance import read_content
from said.review.files import read_stable_bytes
from said.review.store import ReviewStore

SEALED = {"_key", "verborgen"}
DOCUMENT_LIMIT = 32 * 1024 * 1024
COVER_LIMIT = 4 * 1024 * 1024
SCENE_REGISTER_LIMIT = 256 * 1024
SCENE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,95}\Z")
WORKSPACE_ID = re.compile(r"[a-f0-9]{20}\Z")
SHA256 = re.compile(r"[a-f0-9]{64}\Z")


@lru_cache(maxsize=1)
def source_fields():
    return json.loads(files(__package__).joinpath("i18n/de/source-fields.json").read_text(encoding="utf-8"))


def plain(path: Path, *, key=False) -> Path:
    path = path.absolute()
    forbidden = SEALED - ({"_key"} if key else set())
    for item in (path, *path.parents):
        if item.name.casefold().rstrip(" .") in forbidden:
            raise ValueError("Sealed path")
        try:
            attributes = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(attributes.st_mode) or getattr(attributes, "st_file_attributes", 0) & 0x400:
            raise ValueError("Linked paths are not allowed")
    return path


def local_path(root: Path, relative, *, key=False) -> Path:
    relative = Path(relative)
    if relative.is_absolute() or relative.anchor or ".." in relative.parts or any(":" in p for p in relative.parts):
        raise ValueError("Path must be relative to the workspace")
    path = plain(root / relative, key=key)
    if not path.resolve().is_relative_to(root):
        raise ValueError("Path outside workspace")
    return path


def document(root, relative, default=None):
    path = local_path(root, relative)
    try:
        return json.loads(read_stable_bytes(path, limit=DOCUMENT_LIMIT).decode("utf-8-sig"))
    except FileNotFoundError:
        return default


def data_dir():
    return store_path().parent.resolve()


def scene_register_view(register):
    """Project the pinned local producer contract without exposing source paths."""
    if (not isinstance(register, dict)
            or register.keys() != {"schema", "title_id", "title_name", "build_id", "coverage",
                                   "scenes", "pilot", "catalog_counts", "sources"}
            or register["schema"] != "said.local.scene-register-slice.v1"
            or not isinstance(register["sources"], dict)
            or not isinstance(register["scenes"], list) or len(register["scenes"]) > 1000):
        raise ValueError("Invalid scene register")

    sources, rows, coverage = register["sources"], register["scenes"], register["coverage"]

    def text(value):
        return isinstance(value, str) and 1 <= len(value) <= 140 and value.isprintable() and bool(value.strip())

    def ident(value):
        return isinstance(value, str) and bool(SCENE_ID.fullmatch(value))

    def count(value):
        return type(value) is int and 0 <= value <= 2**53 - 1

    def references(value):
        if (not isinstance(value, list) or not value or any(not isinstance(ref, str) or ref not in sources
                                                            for ref in value)
                or len(set(value)) != len(value)):
            raise ValueError("Invalid scene evidence reference")
        return len(value)

    def counts(values):
        if not isinstance(values, list) or len(values) > 40:
            raise ValueError("Invalid scene counts")
        output = []
        for value in values:
            if (not isinstance(value, dict) or value.keys() != {"key", "unit", "value", "sources"}
                    or not ident(value["key"]) or not ident(value["unit"]) or not count(value["value"])):
                raise ValueError("Invalid scene count")
            references(value["sources"])
            output.append({key: value[key] for key in ("key", "unit", "value")})
        return output

    if (not text(register["build_id"]) or not isinstance(coverage, dict)
            or coverage.keys() != {"scope", "known_scenes", "total_scenes", "complete"}
            or not text(coverage["scope"]) or not count(coverage["known_scenes"])
            or coverage["known_scenes"] != len(rows) or type(coverage["complete"]) is not bool
            or (coverage["complete"] and (not count(coverage["total_scenes"])
                                          or coverage["total_scenes"] != len(rows)))
            or (not coverage["complete"] and coverage["total_scenes"] is not None)):
        raise ValueError("Invalid scene register coverage")
    for value in sources.values():
        if (not isinstance(value, dict) or not isinstance(value.get("sha256"), str)
                or not SHA256.fullmatch(value["sha256"])):
            raise ValueError("Invalid scene evidence pin")

    scenes, seen = [], set()
    for scene in rows:
        if (not isinstance(scene, dict)
                or scene.keys() != {"scene_id", "display_name", "identity_status", "engine_window",
                                    "sources", "native_ids", "counts", "variants"}
                or not ident(scene["scene_id"]) or scene["scene_id"] in seen or not text(scene["display_name"])
                or scene["identity_status"] != "locally_evidenced"
                or (scene["engine_window"] is not None and not isinstance(scene["engine_window"], dict))
                or not isinstance(scene["variants"], list) or len(scene["variants"]) > 40):
            raise ValueError("Invalid scene register row")
        seen.add(scene["scene_id"])
        evidence = references(scene["sources"])
        variants, variant_ids = [], set()
        for value in scene["variants"]:
            if (not isinstance(value, dict) or value.keys() - {"artifact_sha256"} !=
                    {"variant_id", "kind", "state", "sources", "window_ms"}
                    or not ident(value["variant_id"]) or value["variant_id"] in variant_ids
                    or value["kind"] not in ("working_cut", "archive_overlay", "recorded_playback", "source_analysis")
                    or value["state"] not in ("unreleased", "historical", "source_bound")
                    or (value["window_ms"] is not None and (not count(value["window_ms"]) or not value["window_ms"]))):
                raise ValueError("Invalid scene variant")
            variant_ids.add(value["variant_id"])
            variants.append({key: value[key] for key in ("variant_id", "kind", "state", "window_ms")}
                            | {"evidence": references(value["sources"])})
        scenes.append({"id": scene["scene_id"], "label": scene["display_name"], "evidence": evidence,
                       "engine_window_missing": scene["engine_window"] is None,
                       "counts": counts(scene["counts"]), "variants": variants})

    pilot = register["pilot"]
    if (not isinstance(pilot, dict)
            or pilot.keys() != {"scene_id", "cases", "pending", "rejected", "accepted", "manifest_sha256", "sources"}
            or not ident(pilot["scene_id"]) or pilot["scene_id"] not in seen
            or any(not count(pilot[key]) for key in ("cases", "pending", "rejected", "accepted"))
            or pilot["cases"] != pilot["pending"] + pilot["rejected"] + pilot["accepted"]
            or not isinstance(pilot["manifest_sha256"], str) or not SHA256.fullmatch(pilot["manifest_sha256"])):
        raise ValueError("Invalid scene pilot")
    references(pilot["sources"])
    return {"build": register["build_id"], "coverage": coverage, "scenes": scenes,
            "catalog_counts": counts(register["catalog_counts"]),
            "pilot": {key: value for key, value in pilot.items() if key != "sources"}}


@dataclass
class Workspace:
    root: Path
    kind: str = "project"
    read_only: bool = False
    label: str | None = None
    subtitle: str | None = None
    cover: dict | None = None
    scene_register: dict | None = None
    start: dict | None = None
    media: dict | None = None
    disc: dict | None = None
    steam_app_id: str | None = None
    language_group: str | None = None

    def __post_init__(self):
        self.root = plain(Path(self.root)).resolve(strict=True)
        self._root_identity = self.root.stat()
        if not stat.S_ISDIR(self._root_identity.st_mode):
            raise ValueError("Workspace must be a directory")
        key = self.kind + ":" + os.path.normcase(str(self.root))
        self.id = hashlib.sha256(key.encode()).hexdigest()[:20]
        self.review = None
        if self.kind == "review":
            self.review = ReviewStore([self.root], path_guard=self.review_path)

    def review_path(self, path, *, key=False):
        path = Path(path).absolute()
        if not path.is_relative_to(self.root):
            raise ValueError("Listening inputs must be inside the registered root")
        return local_path(self.root, path.relative_to(self.root), key=key)

    def title_icon(self):
        """Explicit Steam binding only. No account lookup, network or guessed title match."""
        if self.cover:
            return self.cover_image()
        return self.title_art("icon")

    def title_art(self, kind):
        """Fixed filenames in a registered Steam cache or local custom grid folder."""
        app = self.steam_app_id
        files = {
            "icon": (f"{app}/icon.jpg", f"{app}_icon.jpg", f"{app}/logo.png", f"{app}/library_600x900.jpg"),
            "cover": (f"{app}p.png", f"{app}p.jpg", f"{app}/library_600x900.jpg"),
            "hero": (f"{app}_hero.png", f"{app}_hero.jpg", f"{app}/library_hero.jpg"),
            "logo": (f"{app}_logo.png", f"{app}/logo.png"),
        }
        cache = os.getenv("SAID_STEAM_LIBRARYCACHE")
        if (not cache or not Path(cache).is_absolute() or cache.startswith(("//", "\\\\"))
                or not re.fullmatch(r"[1-9][0-9]{0,9}", self.steam_app_id or "")):
            raise FileNotFoundError("No registered Steam icon")
        root = plain(Path(cache)).resolve(strict=True)
        for relative in files[kind]:
            path = local_path(root, relative)
            if path.is_file():
                return self._image(path, read_stable_bytes(path, limit=COVER_LIMIT))
        raise FileNotFoundError("No local artwork")

    def cover_image(self):
        if not self.cover:
            return self.title_art("cover")
        path = local_path(data_dir(), self.cover["path"])
        data = read_content(path, max_bytes=COVER_LIMIT, expected_sha256=self.cover["sha256"])
        return self._image(path, data)

    @staticmethod
    def _image(path, data):
        extension = path.suffix.lower()
        if extension in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8\xff"):
            return data, "image/jpeg"
        if extension == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"):
            return data, "image/png"
        if extension == ".webp" and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            return data, "image/webp"
        raise ValueError("Unsupported cover image")

    def scene_inventory(self):
        pin = self.scene_register
        if not pin or self.kind != "project":
            raise FileNotFoundError("Scene register is unavailable")
        path = local_path(self.root, pin["path"])
        data = read_content(path, max_bytes=SCENE_REGISTER_LIMIT, expected_sha256=pin["sha256"])
        register = json.loads(data.decode("utf-8-sig"))
        return scene_register_view(register)

    def has_pilot_manifest(self, digest, count):
        if self.kind != "review" or not self.read_only:
            return False
        try:
            manifest = read_content(local_path(self.root, "cases.json"), max_bytes=SCENE_REGISTER_LIMIT,
                                    expected_sha256=digest)
            rows = json.loads(manifest.decode("utf-8-sig"))
            return isinstance(rows, list) and len(rows) == count
        except (OSError, ValueError):
            return False

    def metadata(self):
        config = document(self.root, "text-job.json", {}) or {}
        episode = document(self.root, "episode.json", {}) or {}
        source = config.get("source")
        source_path = source.get("path") if isinstance(source, dict) else None
        source_name = Path(source_path.replace("\\", "/")).name if isinstance(source_path, str) else ""
        label = self.label or episode.get("title") or self.root.name
        start, subtitle = self.start, self.subtitle
        if start:
            # The import is historical evidence. A saved Bible owns the active binding.
            active = bible._current(self.root)
            if active:
                production = active["content"]["production"]
                start = {**start, **{key: production[key] for key in ("work", "edition", "season", "episode")
                                     if isinstance(production.get(key), str)}}
                if start["work"] != self.start["work"]:
                    start["evidence"], start["game"], subtitle = "", "", None
            series = ("S" + (start["season"] or "?") + " E" + (start["episode"] or "?")
                      if start["medium"] == "episode" else "")
            label = " · ".join(filter(None, (start["work"], series, start["edition"])))
        from . import project_plan
        language = {}
        if self.language_group:
            # Siblings share the imported source. The active Bible can later bind
            # one translation to another title, episode or cut.
            binding = [self.language_group, config.get("source_locale")]
            binding.extend((start or {}).get(key) for key in ("medium", "game", "work", "season", "episode", "edition"))
            language = {"language_family": self.language_group,
                        "language_group": hashlib.sha256(json.dumps(binding).encode()).hexdigest()}
            label += " · " + config["target_locale"]
        return {"id": self.id, "label": label,
                **language,
                **(project_plan.describe(self.root) if self.kind == "project" else {}),
                "kind": self.kind, "read_only": self.read_only,
                "source_locale": config.get("source_locale"), "target_locale": config.get("target_locale"),
                **({"media": self.media} if self.media else {}),
                **({"disc": self.disc} if self.disc else {}),
                **({"start": start} if start else {}),
                **({"subtitle": subtitle} if subtitle else {}),
                **({"cover": True} if self.cover else {}),
                **({"steam_app_id": self.steam_app_id} if self.steam_app_id and os.getenv("SAID_STEAM_LIBRARYCACHE")
                   and (not self.start or (start.get("medium") == "game" and
                        all(start.get(k) == self.start.get(k) for k in ("work","game","edition")))) else {}),
                **({"scene_register": True} if self.scene_register and self.kind == "project" else {}),
                **({"source_name": source_name} if source_name else {})}


def registered(projects=(), reviews=(), *, read_only=False):
    data = document(data_dir(), "workspaces.json", {}) or {}
    specs = data.get("workspaces", [])
    if not isinstance(specs, list) or len(specs) > 100:
        raise ValueError("Invalid workspace list")
    entries = {}
    for spec in [*specs, *({"path": p, "kind": "project"} for p in projects),
                 *({"path": p, "kind": "review"} for p in reviews)]:
        kind = spec.get("kind", "project")
        if kind not in {"project", "review"}:
            raise ValueError("Unknown workspace kind")
        path = Path(spec["path"]).expanduser()
        path = plain(path).resolve(strict=True)
        key = (os.path.normcase(str(path)), kind)
        previous = entries.get(key)
        cover = spec.get("cover", previous.cover if previous else None)
        if (not isinstance(cover, dict) or cover.keys() != {"path", "sha256"}
                or not isinstance(cover["path"], str) or not isinstance(cover["sha256"], str)
                or not SHA256.fullmatch(cover["sha256"])):
            cover = None
        scene_register = spec.get("scene_register", previous.scene_register if previous else None)
        if (not isinstance(scene_register, dict) or scene_register.keys() - {"pilot_workspace"} != {"path", "sha256"}
                or ("pilot_workspace" in scene_register and (not isinstance(scene_register["pilot_workspace"], str)
                    or not WORKSPACE_ID.fullmatch(scene_register["pilot_workspace"])))
                or not isinstance(scene_register["path"], str)
                or not isinstance(scene_register["sha256"], str)
                or not SHA256.fullmatch(scene_register["sha256"])):
            scene_register = None
        subtitle = spec.get("subtitle", previous.subtitle if previous else None)
        app_id = str(spec.get("steam_app_id", previous.steam_app_id if previous else ""))
        entries[key] = Workspace(path, kind, read_only or spec.get("read_only") is True
                                 or bool(previous and previous.read_only),
                                 spec.get("label") or (previous.label if previous else None),
                                 subtitle if isinstance(subtitle, str) else None, cover, scene_register,
                                 steam_app_id=app_id if re.fullmatch(r"[1-9][0-9]{0,9}", app_id) else None)
    return {entry.id: entry for entry in entries.values()}
