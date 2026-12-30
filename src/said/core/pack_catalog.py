"""Read a said-profiles release without executing repository code."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPException
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
from typing import Protocol
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .provenance import hash_bytes

KINDS = {
    "title", "engine", "middleware", "platform", "evidence", "bible", "register", "media", "model",
    "dialogue", "dialogue-shard", "locale_research", "pronunciation", "model_registry",
}
GAME_KINDS = {"title", "engine", "middleware", "platform", "evidence"}
SELECT_KINDS = ("game", *sorted(KINDS))
METADATA_LIMIT = 8 * 1024**2
# The release index covers every pack, including unselected languages and works.
INDEX_LIMIT = 16 * 1024**2
MODEL_LIMIT = 2 * 1024**3
ENTRY_LIMIT = 25_000
INDEX = "index.json"
PUBLIC_INDEX_SCHEMA = "said.profiles.index.v2"
PRIVATE_INDEX_SCHEMA = "said.profiles.private-index.v1"
SUMS = "SHA256SUMS"
SIGNATURE = SUMS + ".sig"
REPO_FILES = {
    ".gitattributes", ".github/workflows/pages.yml", ".gitignore",
    "CONTRIBUTING.md", "LICENSE", "README.md",
    "docs/catalog-workflow.svg", "docs/said-profiles.svg", "docs/said-profiles-identity.svg",
    ".agents/skills/said-profiles-bible/SKILL.md", ".agents/skills/said-profiles-game/SKILL.md",
    ".agents/skills/said-profiles-lookup/SKILL.md", ".claude/skills/said-profiles-bible/SKILL.md",
    ".claude/skills/said-profiles-game/SKILL.md", ".claude/skills/said-profiles-lookup/SKILL.md",
    "site/build.py", "site/config.json", "site/src/app.js", "site/src/entry.js",
    "site/src/i18n/de.json", "site/src/i18n/en.json", "site/src/shell.html", "site/src/style.css",
    "tools/dialogue_context.py", "tools/test_bible_context.py",
    "tools/build_index.py", "tools/compaction.py", "tools/dubmod.py", "tools/export_bible_context.py",
    "tools/bible_inheritance.py", "tools/bible_scope.py",
    "tools/bible_titles.py", "tools/bible_work_ids.py",
    "tools/test_bible_cues.py", "tools/test_bible_inheritance.py",
    "tools/test_bible_scope.py", "tools/test_bible_titles.py",
    "tools/test_bible_transfer.py", "tools/test_bible_work_ids.py",
    "tools/ingest_return.py",
    "tools/new_dubmod.py", "tools/repository.py", "tools/return_data.py", "tools/validate.py",
}
SHA256 = re.compile(r"[a-f0-9]{64}")
PACK_ID = re.compile(r"[a-z]+(?:-[a-z]+)*(?::[A-Za-z0-9][A-Za-z0-9._-]*)+")
PATH_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
DEVICE_NAME = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])", re.IGNORECASE)


class PackError(ValueError):
    kind = "packs"


class SignatureVerifier(Protocol):
    def __call__(self, manifest: bytes, signature: bytes, /) -> None:
        """Return normally for a valid signature or raise for verification failure."""


def ed25519_verifier(key_hex: str) -> SignatureVerifier:
    if not re.fullmatch(r"[a-fA-F0-9]{64}", key_hex):
        raise PackError("Use a 32-byte Ed25519 public key in hexadecimal")
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as error:
        raise PackError("Ed25519 verification requires the optional cryptography package") from error
    public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(key_hex))

    def verify(manifest, signature):
        try:
            public_key.verify(signature, manifest)
        except InvalidSignature as error:
            raise PackError("Invalid detached Ed25519 signature") from error

    return verify


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PackError("Duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_):
    raise PackError("Non-finite value in JSON")


def json_object(raw: bytes) -> dict:
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
    if not isinstance(value, dict):
        raise PackError("Expected a JSON object")
    return value


def parent_ids(value) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and PACK_ID.fullmatch(item) for item in value):
        raise PackError("Invalid inheritance list")
    if len(set(value)) != len(value):
        raise PackError("Duplicate inheritance link")
    return tuple(value)


def safe_relative_path(path: str) -> bool:
    parts = path.split("/")
    if path.startswith("locales/_shared/"):
        parts = [parts[0], *parts[2:]]
    return len(path) <= 240 and all(
        PATH_COMPONENT.fullmatch(part) and not part.endswith(".")
        and not DEVICE_NAME.fullmatch(part.split(".")[0])
        for part in parts
    )


def _repository_file(path: str) -> bool:
    if path in REPO_FILES:
        return True
    name = path.removeprefix("community/dubmods/_examples/")
    return name != path and "/" not in name and name.endswith(".json") and safe_relative_path(name)


def _data_limit(path: str) -> int:
    suffix = PurePosixPath(path).suffix
    if path.startswith("dialogue/") and path.endswith((".jsonl", ".jsonl.zst")):
        return METADATA_LIMIT
    if suffix in {".json", ".md"}:
        return METADATA_LIMIT
    if suffix == ".safetensors" and path.startswith("models/"):
        return MODEL_LIMIT
    raise PackError(f"Forbidden file type: {path}")


def _plain_entry(name: str, info: os.stat_result, directory: bool) -> os.stat_result:
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise PackError(f"Expected a regular {'directory' if directory else 'file'}: {name}")
    return info


def plain_path(path: Path, *, directory: bool = False) -> os.stat_result:
    return _plain_entry(path.name, path.lstat(), directory)


def local_files(root: Path, *, skip_git: bool = False) -> set[str]:
    names = set()
    entries = 0
    is_checkout = False
    pending = [root]
    while pending:
        base = pending.pop()
        # Recheck directories immediately before descent. On Windows the
        # directory listing already contains the attributes for regular files.
        plain_path(base, directory=True)
        if base == root:
            is_checkout = skip_git and (root / ".git").exists()
        with os.scandir(base) as children:
            for entry in children:
                if skip_git and base == root and entry.name == ".git":
                    continue
                info = entry.stat(follow_symlinks=False)
                directory = stat.S_ISDIR(info.st_mode)
                _plain_entry(entry.name, info, directory)
                if directory and is_checkout and base == root / "site" and entry.name == "dist":
                    continue
                entries += 1
                if entries > 2 * ENTRY_LIMIT:
                    raise PackError("Too many entries in the release directory")
                path = base / entry.name
                if directory:
                    pending.append(path)
                else:
                    names.add(path.relative_to(root).as_posix())
                    if len(names) > ENTRY_LIMIT + 2:
                        raise PackError("Too many files in the release directory")
    return names


def _https(url: str):
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or any(char.isspace() for char in url)):
        raise PackError("Pack source must use HTTPS without credentials")
    return parts


class HTTPSOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _https(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Source:
    def __init__(self, location: str | Path):
        location = os.fspath(location)
        if "://" in location:
            parts = _https(location)
            if parts.query or parts.fragment or "?" in location or "#" in location:
                raise PackError("Use a raw file base URL without a query or fragment")
            self.location = location.rstrip("/")
            self.root = None
            self.opener = build_opener(HTTPSOnly())
        else:
            self.root = Path(location).expanduser().resolve()
            self.location = str(self.root)

    @contextmanager
    def open(self, relative: str):
        if self.root is not None:
            path = self.root
            plain_path(path, directory=True)
            for component in relative.split("/")[:-1]:
                path = path / component
                plain_path(path, directory=True)
            path = self.root / relative
            plain_path(path)
            with path.open("rb") as stream:
                yield stream
        else:
            url = self.location + "/" + quote(relative, safe="/")
            request = Request(url, method="GET", headers={"User-Agent": "SAID"})
            try:
                with self.opener.open(request, timeout=30) as stream:
                    yield stream
            except HTTPException as error:
                raise PackError(f"Incomplete HTTPS response: {relative}") from error

    def read(self, relative: str, limit: int) -> bytes:
        with self.open(relative) as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise PackError(f"Size limit exceeded: {relative}")
        return raw

    def catalog(self, pin: str | None = None, verifier: SignatureVerifier | None = None,
                *, private: bool = False) -> Catalog:
        if private and self.root is None:
            raise PackError("Private catalogs require a local directory")
        sums = self.read(SUMS, METADATA_LIMIT)
        # Get-FileHash prints uppercase hexadecimal. Normalize user input only.
        if pin is not None and (not isinstance(pin, str) or not pin.isascii()
                                or not SHA256.fullmatch(pin.lower()) or hash_bytes(sums) != pin.lower()):
            raise PackError("SHA256SUMS does not match the release pin")
        if verifier is not None:
            verifier(sums, self.read(SIGNATURE, 4096))
        catalog = Catalog(self.read(INDEX, INDEX_LIMIT), sums, private=private)
        if self.root is not None:
            extra = local_files(self.root, skip_git=True) - catalog.checksums.keys() - {SUMS, SIGNATURE}
            if extra:
                raise PackError(f"Unlisted source file: {min(extra)}")
        return catalog


@dataclass(frozen=True)
class Pack:
    id: str
    kind: str
    version: str | int
    path: str
    sha256: str
    size: int
    inherits: tuple[str, ...]

    def summary(self) -> dict:
        return {"id": self.id, "kind": self.kind, "version": self.version}


class Catalog:
    def __init__(self, index: bytes, sums: bytes, *, private: bool = False):
        self.index, self.sums = index, sums
        self.pin = hash_bytes(sums)
        self.checksums = self._checksums(sums)
        if self.checksums.get(INDEX) != hash_bytes(index):
            raise PackError("index.json does not match SHA256SUMS")
        content = json_object(index)
        rows = content.get("profiles")
        expected = PRIVATE_INDEX_SCHEMA if private else PUBLIC_INDEX_SCHEMA
        if content.get("schema") != expected or not isinstance(rows, list) or len(rows) > ENTRY_LIMIT:
            raise PackError("Unsupported pack index")
        self.kinds = KINDS | {"build"} if private else KINDS
        self.packs: dict[str, Pack] = {}
        self.paths: dict[str, Pack] = {}
        self.works: list[dict] = []
        franchises = content.get("bible_franchises", {})
        if not isinstance(franchises, dict):
            raise PackError("Invalid Bible franchise index")
        for row in rows:
            pack = self._pack(row)
            if pack.id in self.packs or pack.path in self.paths:
                raise PackError(f"Duplicate pack ID or path: {pack.id}")
            self.packs[pack.id] = self.paths[pack.path] = pack
            if "work" in row:
                self.works.append(self._work(pack, row["work"], franchises))
        self.resolve(self.packs)

    @staticmethod
    def _work(pack: Pack, row, franchises: dict) -> dict:
        path = PurePosixPath(pack.path)
        if pack.kind != "bible" or len(path.parts) != 4 or path.parts[0] != "bibles" or path.parts[2] != "works":
            raise PackError("Work metadata must belong to a Bible work")
        if not isinstance(row, dict):
            raise PackError("Invalid Bible work metadata")

        def display(value):
            return isinstance(value, str) and 0 < len(value) <= 512 and bool(value.strip()) and "\x00" not in value

        franchise = path.parts[1]
        title, medium = row.get("title"), row.get("medium")
        franchise_name = franchises.get(franchise, franchise)
        names = row.get("aliases", [])
        editions = row.get("editions", {})
        continuities = row.get("continuities", [])
        roles = row.get("original_languages", {})
        year = row.get("year")
        if (not all(display(value) for value in (title, medium, franchise_name))
                or not isinstance(names, list) or not all(display(value) for value in names)
                or not isinstance(editions, dict)
                or not all(display(key) and display(value) for key, value in editions.items())
                or not isinstance(continuities, list) or not all(display(value) for value in continuities)
                or not isinstance(roles, dict)
                or not all(display(role) and isinstance(locales, list) and all(display(tag) for tag in locales)
                           for role, locales in roles.items())
                or (year is not None and type(year) is not int)):
            raise PackError("Invalid Bible work metadata")
        return {"pack": pack.id, "work": path.stem, "franchise": franchise, "franchise_name": franchise_name,
                "title": title, "medium": medium, "aliases": names, "editions": editions, "continuities": continuities,
                "original_languages": roles, "year": year}

    @staticmethod
    def _checksums(raw: bytes) -> dict[str, str]:
        checksums = {}
        folded = set()
        for line in raw.decode("utf-8").splitlines():
            digest, separator, path = line.partition("  ")
            repository_file = _repository_file(path)
            if (not separator or not SHA256.fullmatch(digest)
                    or (not repository_file and not safe_relative_path(path))
                    or path.casefold() in folded or path in {SUMS, SIGNATURE}):
                raise PackError("Invalid SHA256SUMS entry")
            if not repository_file:
                _data_limit(path)
            checksums[path] = digest
            folded.add(path.casefold())
            if len(checksums) > ENTRY_LIMIT:
                raise PackError("Too many files in SHA256SUMS")
        directories = {}
        for path in checksums:
            for parent in PurePosixPath(path).parents:
                spelling = parent.as_posix()
                key = spelling.casefold()
                if key in folded or directories.setdefault(key, spelling) != spelling:
                    raise PackError("Paths collide in SHA256SUMS")
        return checksums

    def _pack(self, row) -> Pack:
        if not isinstance(row, dict):
            raise PackError("Invalid pack record")
        identifier, kind, path, digest, size, version = (
            row.get(key) for key in ("id", "kind", "path", "sha256", "size", "version")
        )
        if (not isinstance(identifier, str) or len(identifier) > 160 or not PACK_ID.fullmatch(identifier)
                or not isinstance(kind, str) or kind not in self.kinds or not identifier.startswith(kind.replace("_", "-") + ":")
                or not isinstance(path, str) or _repository_file(path) or path == INDEX
                or not isinstance(digest, str) or self.checksums.get(path) != digest
                or type(size) is not int or not 0 < size <= _data_limit(path)
                or not (type(version) is int and version > 0 or isinstance(version, str) and 0 < len(version) <= 64)):
            raise PackError("Invalid pack record or checksum binding")
        expected = {"model": (".safetensors",), "dialogue-shard": (".json", ".jsonl", ".jsonl.zst")}.get(kind, (".json",))
        if not path.endswith(expected) or (kind in {"dialogue", "dialogue-shard"} and not path.startswith("dialogue/")):
            raise PackError(f"Unexpected file type for {identifier}")
        return Pack(identifier, kind, version, path, digest, size, parent_ids(row.get("inherits", [])))

    def select(self, kinds) -> list[str]:
        selected = GAME_KINDS if "game" in kinds else set()
        return [pack.id for pack in self.packs.values() if pack.kind in selected or pack.kind in kinds]

    def resolve(self, identifiers, extra_parents=None) -> list[str]:
        """Resolve parent-first, also accepting parents discovered in verified editions."""
        visiting, found = set(), {}

        def visit(identifier):
            if identifier not in self.packs:
                raise PackError(f"Missing pack: {identifier}")
            if identifier in visiting:
                raise PackError(f"Inheritance cycle: {identifier}")
            if identifier in found:
                return
            if len(visiting) >= 128:
                raise PackError("Pack inheritance exceeds 128 levels")
            visiting.add(identifier)
            pack = self.packs[identifier]
            for parent in pack.inherits:
                visit(parent)
            if extra_parents is not None:
                for parent in extra_parents(pack):
                    visit(parent)
            visiting.remove(identifier)
            found[identifier] = None

        for identifier in identifiers:
            visit(identifier)
        return list(found)
