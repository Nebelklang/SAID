"""Install and verify a local selection from one immutable pack release."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import unicodedata
from uuid import uuid4

from .jobs import _while_shared, exclusive_rename_supported, project_lock, read_json, rename_exclusive, write_receipt
from .pack_catalog import (
    GAME_KINDS, INDEX, INDEX_LIMIT, METADATA_LIMIT, SUMS, Catalog, PackError, Source,
    SHA256, ed25519_verifier, json_object, local_files, parent_ids, plain_path,
)
from .provenance import hash_bytes, hash_file

# The publishing owner can set the canonical raw base here once it exists.
DEFAULT_SOURCE: str | None = None
SELECTION_LIMIT = 4 * 1024**3
GENERATION = re.compile(r"[a-f0-9]{32}")
TENSOR_WIDTHS = {
    "BOOL": 1, "U8": 1, "I8": 1, "U16": 2, "I16": 2, "F16": 2, "BF16": 2,
    "I32": 4, "U32": 4, "F32": 4, "I64": 8, "U64": 8, "F64": 8,
}


def _signature_paths(paths):
    if not isinstance(paths, list):
        return None
    result = []
    for path in paths:
        if (not isinstance(path, str) or re.search(r'[\\:*?\[\]<>|"\x00-\x1f]', path)
                or any(part in {"", ".", ".."} for part in path.split("/"))):
            return None
        result.append(path.lower())
    return tuple(dict.fromkeys(result))


def store_path() -> Path:
    override = os.getenv("SAID_DATA_DIR")
    if override:
        return Path(override).expanduser() / "packs"
    if os.name == "nt":
        base = os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        xdg = Path(os.getenv("XDG_DATA_HOME", ""))
        base = xdg if xdg.is_absolute() else Path.home() / ".local" / "share"
    return Path(base) / "said" / "packs"


def _validate_tensors(path: Path, size: int):
    with path.open("rb") as stream:
        length = int.from_bytes(stream.read(8), "little")
        if not 0 < length <= min(METADATA_LIMIT, size - 8):
            raise PackError("Invalid safetensors header size")
        header = json_object(stream.read(length))
    spans = []
    for name, tensor in header.items():
        if name == "__metadata__":
            if not isinstance(tensor, dict) or not all(isinstance(value, str) for value in tensor.values()):
                raise PackError("Invalid safetensors metadata")
            continue
        if not isinstance(tensor, dict) or tensor.keys() != {"dtype", "shape", "data_offsets"}:
            raise PackError("Invalid safetensors tensor")
        start_end, shape, dtype = tensor["data_offsets"], tensor["shape"], tensor["dtype"]
        if (not isinstance(dtype, str) or dtype not in TENSOR_WIDTHS or not isinstance(shape, list)
                or not isinstance(start_end, list) or len(start_end) != 2 or len(shape) > 128
                or not all(type(n) is int and 0 <= n <= size for n in start_end + shape)):
            raise PackError("Invalid safetensors tensor dimensions")
        width = TENSOR_WIDTHS[dtype]
        for dimension in shape:
            width *= dimension
        start, end = start_end
        if end - start != width:
            raise PackError("Invalid safetensors tensor size")
        spans.append((start, end))
    cursor = 0
    for start, end in sorted(spans):
        if start != cursor:
            raise PackError("Invalid safetensors tensor offsets")
        cursor = end
    if not spans or cursor != size - 8 - length:
        raise PackError("Invalid safetensors payload size")


def _verify_file(path: Path, relative: str, digest: str, size: int | None, limit: int):
    actual = plain_path(path).st_size
    if actual > limit or (size is not None and actual != size):
        raise PackError(f"Unexpected size: {relative}")
    if hash_file(path) != digest:
        raise PackError(f"Checksum mismatch: {relative}")
    if relative.endswith(".json"):
        return actual, json_object(path.read_bytes())
    if relative.endswith(".safetensors"):
        _validate_tensors(path, actual)
    elif not relative.endswith(".jsonl.zst") and any(ord(char) < 32 and char not in "\t\n\r" for char in path.read_text(encoding="utf-8")):
        raise PackError(f"Invalid text file: {relative}")
    return actual, None


class Selection:
    """Walk the same verified file set during staging and offline verification."""

    def __init__(self, catalog, roots, folder, obtain):
        self.catalog, self.folder, self.obtain = catalog, folder, obtain
        self.paths = set()
        self.private_builds = {}
        self.size = 0
        self.ids = catalog.resolve(roots, self._dependencies)
        attached = {catalog.paths[path].id for path in self.paths & catalog.paths.keys()}
        self.ids.extend(sorted(attached.difference(self.ids)))

    def _file(self, relative, size=None):
        if relative not in self.catalog.checksums:
            raise PackError(f"Missing checksum: {relative}")
        limit = min(SELECTION_LIMIT - self.size, size if size is not None else METADATA_LIMIT)
        digest = self.catalog.checksums[relative]
        self.obtain(relative, digest, size, limit)
        actual, content = _verify_file(self.folder / relative, relative, digest, size, limit)
        if relative not in self.paths:
            self.paths.add(relative)
            self.size += actual
        return content

    def _dependencies(self, pack):
        if pack.path in self.paths:
            # Evidence may already have been verified as a title sidecar.
            return ()
        data = self._file(pack.path, pack.size)
        if pack.kind == "build":
            from .private_build import validate_binding
            self.private_builds[pack.id] = validate_binding(pack, data, self.catalog, self._file)
        if pack.kind == "model":
            card = PurePosixPath(pack.path).with_name("MODEL-CARD.md").as_posix()
            if card not in self.paths:
                self._file(card)
        if pack.kind == "title" and "evidence_index" in data:
            evidence = PurePosixPath(pack.path).with_name("evidence-index.json").as_posix()
            if data["evidence_index"] != "evidence-index.json" or evidence not in self.catalog.paths:
                raise PackError(f"Invalid evidence binding: {pack.id}")
            if evidence not in self.paths:
                self._file(evidence, self.catalog.paths[evidence].size)
        if pack.kind == "dialogue":
            self._dialogue_index(pack, data)
        elif pack.kind == "dialogue-shard":
            self._dialogue_part(pack, data)
        if pack.kind not in GAME_KINDS:
            return ()
        editions = data.get("editions", [])
        if not isinstance(editions, list) or not all(isinstance(edition, dict) for edition in editions):
            raise PackError(f"Invalid editions: {pack.id}")
        parents = parent_ids(data.get("inherits", []))
        if parents != pack.inherits and pack.kind != "evidence":
            raise PackError(f"Inheritance differs from the index: {pack.id}")
        return [parent for edition in editions for parent in parent_ids(edition.get("inherits", []))]


    def _dialogue_index(self, pack, manifest):
        from said.dialogue import catalogue, transport

        parts = transport.check_index(manifest)
        prefix = f"dialogue/{manifest['work']}/{manifest['build']}/"
        if pack.id != transport.map_id(manifest) or pack.path != prefix + "map.json" or pack.version != manifest["revision"]:
            raise PackError("Dialogue map identity differs from the index")
        inherited = manifest["inherits"]
        candidates = {"media"} if inherited["schema"] == "said.media.format.v1" else GAME_KINDS
        expected = [parent for parent in pack.inherits
                    if self.catalog.packs[parent].kind in candidates and parent.split(":", 1)[1] == inherited["id"]
                    and ("1.0.0" if self.catalog.packs[parent].kind == "media"
                         and self.catalog.packs[parent].version == 1 else self.catalog.packs[parent].version)
                    == inherited["version"]]
        if len(expected) != 1 or len(pack.inherits) != 1:
            raise PackError("Dialogue map parent differs from the index")
        for part in parts.values():
            identity = transport.pack_id(manifest, part)
            indexed = self.catalog.packs.get(identity)
            parents = (pack.id,)
            if part["kind"] == "locale":
                parents += (transport.pack_id(manifest, parts[part["core"]]),)
            if (not indexed or indexed.kind != "dialogue-shard" or
                    (indexed.path, indexed.sha256, indexed.version, indexed.inherits) !=
                    (prefix + transport.part_path(part), part["sha256"], pack.version, parents)):
                raise PackError(f"Dialogue part binding differs from the index: {identity}")
        for shard in manifest.get("shards", []):
            identity = f"dialogue-shard:{manifest['work']}:{manifest['build']}:{shard['prefix']}"
            indexed = self.catalog.packs.get(identity)
            if (not indexed or indexed.kind != "dialogue-shard" or
                    (indexed.path, indexed.sha256, indexed.version, indexed.inherits) !=
                    (prefix + catalogue.shard_name(shard["prefix"]), shard["sha256"], pack.version, (pack.id,))):
                raise PackError(f"Dialogue shard binding differs from the index: {identity}")
        if "lines" in manifest:
            catalogue.validate({key: value for key, value in manifest.items() if key != "cuts"})

    def _dialogue_part(self, pack, data):
        from said.dialogue import catalogue, transport

        if not pack.inherits or self.catalog.packs[pack.inherits[0]].kind != "dialogue":
            raise PackError("Dialogue part does not identify its parent map")
        parent = self.catalog.packs[pack.inherits[0]]
        manifest = json_object((self.folder / parent.path).read_bytes())
        identity = pack.id.rsplit(":", 1)[-1]
        parts = transport.check_index(manifest)
        if identity in parts and transport.pack_id(manifest, parts[identity]) == pack.id:
            transport.check_part(manifest, parts[identity], (self.folder / pack.path).read_bytes())
        elif data and any(
                row["prefix"] == data.get("prefix") and pack.sha256 == row["sha256"]
                and pack.path == str(PurePosixPath(parent.path).parent / catalogue.shard_name(row["prefix"]))
                for row in manifest.get("shards", [])):
            catalogue.check_shape(data, "shard", catalogue.schema()["$defs"])
            if (len(data["lines"]) != next(row["count"] for row in manifest["shards"] if row["prefix"] == data["prefix"])
                    or any(data[key] != manifest[key] for key in ("work", "build", "revision"))
                    or any(catalogue.shard_prefix(line["id"]) != data["prefix"] for line in data["lines"])):
                raise PackError("Invalid inline dialogue shard binding")
        else:
            raise PackError("Dialogue part is not declared by its parent map")



# Only expand a numeral next to a known franchise name or its initials.
# Never infer a work's continuity from the spelling of a title.
_SERIES_FORMS = {}
for _n in range(1, 40):
    _roman = "x" * (_n // 10) + ("", "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix")[_n % 10]
    _SERIES_FORMS[_roman] = _SERIES_FORMS[str(_n)] = (_roman, str(_n))


def _numbered_names(franchise, initials, labels):
    """Match the numbered title within a film tie-in or a qualified work ID."""
    prefixes = {franchise}
    if len(initials) >= 2:
        prefixes.add(initials)
    result = {}
    for label in labels:
        for prefix in prefixes:
            if not prefix or prefix not in label:
                continue
            start = " " + prefix + " "
            before, found, tail = (" " + label).partition(start)
            if not found:
                continue
            token, _, rest = tail.partition(" ")
            for number in _SERIES_FORMS.get(token, ()):
                for name in prefixes:
                    query = name + " " + number
                    for alias in (query, name + number) if name == initials else (query,):
                        result[alias] = result.get(alias, False) or not (before or rest)
                        part, _, more = rest.partition(" ")
                        if part.isdecimal():
                            result[alias + " " + part] = not more
    return result


class PackStore:
    def __init__(self, root=None, *, source=None, pin=None, public_key=None, verifier=None, private=False,
                 keep_snapshots=False):
        base = Path(root if root is not None else store_path()).resolve()
        self.root = base.with_name("private-packs") if private and root is None else base
        self.private = private
        self.keep_snapshots = keep_snapshots
        self.source = source
        self.configured_source = None if private else os.getenv("SAID_PACKS_SOURCE")
        self.pin = pin if pin is not None or private else os.getenv("SAID_PACKS_SHA256")
        self.public_key = public_key if public_key is not None or private else os.getenv("SAID_PACKS_PUBLIC_KEY")
        self.verifier = verifier
        self._work_index = None

    def _state(self):
        return read_json(self.root / "state.json", {"current": None, "previous": None})

    def _snapshot(self, receipt):
        generation = receipt["generation"]
        if not GENERATION.fullmatch(generation):
            raise PackError("Invalid pack generation")
        path = self.root / "versions" / generation
        source = Source(path)
        sums = source.read(SUMS, METADATA_LIMIT)
        catalog = Catalog(source.read(INDEX, INDEX_LIMIT), sums, private=self.private)
        if catalog.pin != receipt["pin"]:
            raise PackError("Stored release pin mismatch")
        return path, catalog

    def _source(self, current):
        if self.private:
            if not self.source or "://" in os.fspath(self.source):
                raise PackError("Pass --private-source with a local catalog directory")
            return Source(self.source)
        location = self.source or self.configured_source or (current and current["source"]) or DEFAULT_SOURCE
        if not location:
            raise PackError("Set SAID_PACKS_SOURCE or pass --source with a local directory or HTTPS base URL")
        return Source(location)

    def _fetch_catalog(self, source):
        verifier = self.verifier
        if self.public_key is not None:
            if verifier:
                raise PackError("Specify a public key or a signature verifier")
            verifier = ed25519_verifier(self.public_key)
        return source.catalog(self.pin, verifier, private=self.private)

    def _verify(self, receipt):
        path, catalog = self._snapshot(receipt)
        folder = path / "data"
        files = local_files(path)
        selection = Selection(catalog, receipt["roots"], folder, lambda *_: None)
        expected = {INDEX, SUMS} | {"data/" + relative for relative in selection.paths}
        if files - expected:
            raise PackError(f"Unlisted installed file: {min(files - expected)}")
        if expected - files or selection.ids != receipt["ids"]:
            raise PackError("Installed file set differs from its receipt")
        return selection

    def import_private(self, identifier):
        if not self.private or not identifier.startswith("build:"):
            raise PackError("Select a private build by its build: pack ID")
        return {**self.install([identifier]), "private": True, "build_pack": identifier}

    def open_private_take(self, identifier, source_root):
        from .private_build import read_take

        with project_lock(self.root, "packs open-private-take"):
            current = self._state()["current"]
            if not self.private or not current or identifier not in current["roots"]:
                raise PackError("Private build is not installed")
            selection = self._verify(current)
            binding = selection.private_builds[identifier]
        return {"ok": True, "private": True, "release": current["pin"],
                "build_pack": identifier, "profile": binding["profile"],
                "build_id": binding["build_id"], "take": read_take(binding["take"], source_root)}

    def list(self):
        current = self._state()["current"]
        if not current:
            return {"ok": True, "packs": []}
        with project_lock(self.root, "packs list"):
            current = self._state()["current"]
            path, catalog = self._snapshot(current)
            packs = [
                {**catalog.packs[key].summary(), "requested": key in current["roots"],
                 "path": str(path / "data" / catalog.packs[key].path)}
                for key in current["ids"]
            ]
            return {"ok": True, "release": catalog.pin, "rollback": bool(self._state()["previous"]), "packs": packs}

    @contextmanager
    def open_dialogue(self, identifier):
        """Read a pinned installed map without racing a concurrent pack update."""
        with project_lock(self.root, "packs read dialogue"):
            current = self._state()["current"]
            if not current or identifier not in current["ids"]:
                raise PackError(f"Install dialogue pack {identifier}")
            path, catalog = self._snapshot(current)
            pack = catalog.packs[identifier]
            if pack.kind != "dialogue":
                raise PackError("Expected an installed dialogue map")
            file = path / "data" / pack.path
            _verify_file(file, pack.path, pack.sha256, pack.size, METADATA_LIMIT)
            yield file

    @contextmanager
    def open_register_entry(self, identifier, entry_id, *, release_sha256, content_sha256):
        """Keep one verified installed register entry pinned through its use."""
        if not all(isinstance(pin, str) and SHA256.fullmatch(pin)
                   for pin in (release_sha256, content_sha256)):
            raise PackError("Register release and content SHA-256 are required")
        if not self.root.is_dir():
            raise PackError("Register pack is not installed")
        with project_lock(self.root, "packs read register", write_status=False):
            current = self._state()["current"]
            if not current or identifier not in current["ids"]:
                raise PackError("Register pack is not installed")
            path, catalog = self._snapshot(current)
            if catalog.pin != release_sha256:
                raise PackError("Register release SHA-256 differs from the installed release")
            pack = catalog.packs[identifier]
            if pack.kind != "register":
                raise PackError("Expected an installed register pack")
            if pack.sha256 != content_sha256:
                raise PackError("Register content SHA-256 differs from the installed record")
            raw = Source(path / "data").read(pack.path, METADATA_LIMIT)
            if len(raw) != pack.size or hash_bytes(raw) != pack.sha256:
                raise PackError("Installed register bytes do not match the record")
            data = json_object(raw)
            entries = data.get("entries")
            if data.get("schema") != "said.locale.register.v1" or not isinstance(entries, list):
                raise PackError("Invalid installed register payload")
            matches = [row for row in entries if isinstance(row, dict) and row.get("id") == entry_id]
            if len(matches) != 1:
                raise PackError("Register entry is missing or ambiguous")
            yield matches[0]

    def game_signatures(self, *, psx=False):
        """Read local title identity hints from the active verified pack snapshot."""
        if not self.root.is_dir():
            return ()
        with project_lock(self.root, "packs read game signatures", write_status=False):
            current = self._state()["current"]
            if not current:
                return ()
            path, catalog = self._snapshot(current)
            source = Source(path / "data")
            signatures = []
            for key in current["ids"]:
                pack = catalog.packs[key]
                if pack.kind != "title":
                    continue
                raw = source.read(pack.path, METADATA_LIMIT)
                if len(raw) != pack.size or hash_bytes(raw) != pack.sha256:
                    raise PackError("Installed title bytes do not match the record")
                data = json_object(raw)
                identity, title = data.get("build_identity"), data.get("title")
                if not isinstance(identity, dict) or not isinstance(title, dict):
                    continue
                if psx:
                    hashes = [identity.get(k) for k in ("track1_sha256", "cdda_payload_sha256")]
                    if (identity.get("platform") == "psx" and title.get("platform") == "psx"
                            and all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in hashes)
                            and all(isinstance(s, str) and 0 < len(s) <= 160 and s.isprintable()
                                    for s in (identity.get("serial"), title.get("display_name"), title.get("edition")))):
                        signatures.append({"profile_id": key, "hashes": hashes, "serial": identity["serial"],
                                           "audio_bytes": identity.get("cdda_payload_bytes"),
                                           "display_name": title["display_name"], "edition": title["edition"]})
                    continue
                game_id = title.get("game_id")
                required = _signature_paths(identity.get("required_relative_paths", []))
                excluded = _signature_paths(identity.get("negative_guards", []))
                if (isinstance(game_id, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", game_id)
                        and required and len(required) >= 2 and excluded is not None):
                    signature = {"profile_id": key, "game_id": game_id,
                                 "required_relative_paths": required, "negative_guards": excluded}
                    label = title.get("display_name")
                    if isinstance(label, str) and label.strip() and len(label) <= 160 and label.isprintable():
                        signature["display_name"] = label.strip()
                    signatures.append(signature)
            return tuple(signatures)

    def find(self, query, kinds=()):
        state = self._state()
        current = state["current"]
        if (current and self.source is None and self.pin is None and not self.verifier and self.public_key is None
                and (not self.configured_source or Source(self.configured_source).location == current["source"])):
            with project_lock(self.root, "packs find"):
                current = self._state()["current"]
                _, catalog = self._snapshot(current)
        else:
            catalog = self._fetch_catalog(self._source(current))
        def words(value):
            return re.sub(r"[\s:._-]+", " ", value.casefold()).strip()

        query = words(query)
        ids = catalog.select(kinds) if kinds else catalog.packs
        packs = [catalog.packs[key].summary() for key in ids if query in words(key)]
        return {"ok": True, "release": catalog.pin, "packs": packs}

    def find_works(self, query="", *, medium=None, limit=20):
        """Find works in the verified local catalogue without fetching the work files."""
        if not isinstance(query, str) or len(query) > 160 or type(limit) is not int or not 1 <= limit <= 100:
            raise PackError("Invalid Bible work query")
        result = {"ok": True, "release": None, "works": [], "total": 0}
        if self.private or not self._state()["current"]:
            return result
        def normalize(value):
            return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))

        with project_lock(self.root, "packs find works", write_status=False):
            current = self._state()["current"]
            if not current:
                return result
            generation = current["generation"], current["pin"]
            if self._work_index is None or self._work_index[0] != generation:
                _, catalog = self._snapshot(current)
                index = []
                series = {}
                bundles = {}
                numbered_titles = {}
                for row in catalog.works:
                    title = normalize(row["title"])
                    franchise = normalize(row["franchise_name"])
                    initials = "".join(word[0] for word in franchise.split())
                    labels = [title, normalize(row["work"]), *(normalize(alias) for alias in row["aliases"])]
                    text = " ".join([franchise, initials, *labels])
                    names = _numbered_names(franchise, initials, labels)
                    for match in re.finditer(r" (\w+)", title):
                        token = match[1]
                        if token in _SERIES_FORMS:
                            key = (franchise, title[:match.start()])
                            numbered_titles.setdefault(key, []).append((row["pack"], token))
                    for value in (row["title"], *row["aliases"]):
                        if "&" not in value and "＆" not in value:
                            continue
                        parts = unicodedata.normalize("NFKC", value).split("&")
                        if len(parts) != 2:
                            continue
                        prefix, _, first = normalize(parts[0]).rpartition(" ")
                        second = normalize(parts[1]).partition(" ")[0]
                        if prefix and first in _SERIES_FORMS and second in _SERIES_FORMS:
                            bundles.setdefault((franchise, prefix), []).append((row["pack"], first, second))
                    # Some older packs use the numbered title as the franchise itself.
                    base, _, suffix = franchise.rpartition(" ")
                    if base and suffix in _SERIES_FORMS:
                        names.update(_numbered_names(base, "".join(w[0] for w in base.split()), labels))
                    for name, primary in names.items():
                        series.setdefault(name, {})[row["pack"]] = primary
                    index.append((row, title, text, set(text.split())))
                # Explicit numbered collections also name subseries in wider
                # franchises. A standalone title should precede its collection.
                for (franchise, prefix), items in bundles.items():
                    initials = "".join(word[0] for word in franchise.split()) if prefix == franchise else ""
                    for pack, first, second in items:
                        for token in (first, second):
                            for name in _numbered_names(prefix, initials, [prefix + " " + token]):
                                series.setdefault(name, {})[pack] = False
                    for pack, token in numbered_titles.get((franchise, prefix), ()):
                        for number in _SERIES_FORMS[token]:
                            series.setdefault(prefix + " " + number, {}).setdefault(pack, True)
                self._work_index = generation, index, series
            _, index, series = self._work_index

        wanted = normalize(query)
        terms = wanted.split()
        # Resolve the longest recognized prefix before matching optional qualifiers.
        numbered = None
        for n in range(len(terms), 0, -1):
            numbered = series.get(" ".join(terms[:n]))
            if numbered:
                terms = terms[n:]
                break
        matches = []
        for row, title, text, words in index:
            if medium is not None and row["medium"] != medium:
                continue
            if numbered and row["pack"] not in numbered and title != wanted:
                continue
            if all(word in words if word.isdecimal() else word in text for word in terms):
                secondary = bool(numbered and not terms and not numbered.get(row["pack"]))
                matches.append((title != wanted, secondary, sum(word not in words for word in terms),
                                not title.startswith(wanted), title, row["pack"], row))
        matches.sort()
        return {"ok": True, "release": current["pin"], "works": [deepcopy(match[-1]) for match in matches[:limit]],
                "total": len(matches)}

    def install(self, identifiers, kinds=()):
        if not identifiers and not kinds:
            raise PackError("Specify a pack ID or --kind")
        return self._change("install", identifiers, kinds)

    def update(self):
        return self._change("update")

    def remove(self, identifier):
        return self._change("remove", [identifier])

    def verify(self):
        if not self._state()["current"]:
            return {"ok": True, "files": 0}
        with project_lock(self.root, "packs verify"):
            current = self._state()["current"]
            return {"ok": True, "release": current["pin"], "files": len(self._verify(current).paths)}

    def rollback(self):
        with project_lock(self.root, "packs rollback"):
            state = self._state()
            previous = state["previous"]
            if previous is None:
                raise PackError("No previous pack selection")
            self._verify(previous)
            write_receipt(self.root / "state.json", {"current": previous, "previous": state["current"]})
            return {"ok": True, "release": previous["pin"], "installed": len(previous["ids"])}

    def _change(self, command, identifiers=(), kinds=()):
        if self.keep_snapshots and not exclusive_rename_supported():
            raise PackError("This system cannot exclusively move previous snapshots")
        with project_lock(self.root, "packs " + command):
            state = self._state()
            current = state["current"]
            self._prune(state.values())
            if command == "update" and not (current and current["roots"]):
                return {"ok": True, "changed": False, "installed": 0}
            old_path, old_catalog = self._snapshot(current) if current else (None, None)
            roots = list(current["roots"]) if current else []
            if command == "remove":
                identifier = identifiers[0]
                if not current or identifier not in current["ids"]:
                    raise PackError(f"Pack is not installed: {identifier}")
                if identifier not in roots:
                    raise PackError(f"Pack is required by another selection: {identifier}")
                roots.remove(identifier)
                source, catalog = Source(old_path / "data"), old_catalog
            else:
                source = self._source(current)
                use_cached = (command == "install" and current and self.source is None and self.pin is None
                              and not self.verifier and self.public_key is None and source.location == current["source"])
                catalog = old_catalog if use_cached else self._fetch_catalog(source)
                chosen = [*identifiers, *catalog.select(kinds)]
                if command == "install" and not chosen:
                    raise PackError("No packs match the selection")
                roots = list(dict.fromkeys([*roots, *chosen]))
            if current and roots == current["roots"] and catalog.pin == current["pin"]:
                try:
                    self._verify(current)
                except (ValueError, OSError):
                    pass  # Rebuild from the verified release when cached bytes are damaged.
                else:
                    if command == "remove" or source.location == current["source"]:
                        return {"ok": True, "changed": False, "release": catalog.pin,
                                "installed": len(current["ids"])}
            return self._publish(command, identifiers, source, catalog, roots, current, old_path, old_catalog)

    def _publish(self, command, identifiers, source, catalog, roots, current, old_path, old_catalog):
        versions = self.root / "versions"
        versions.mkdir(exist_ok=True)
        plain_path(versions, directory=True)
        generation = uuid4().hex
        staging = versions / (".stage-" + generation)
        folder = staging / "data"
        folder.mkdir(parents=True)

        def obtain(relative, digest, size, limit):
            target = folder / relative
            if target.is_file():
                return
            target.parent.mkdir(parents=True, exist_ok=True)
            # Reuse unchanged installed payloads, with independent bytes in each generation.
            stream_source = source
            if old_path and old_catalog.checksums.get(relative) == digest:
                candidate = old_path / "data" / relative
                try:
                    info = plain_path(candidate)
                    if info.st_size <= limit and hash_file(candidate) == digest:
                        stream_source = Source(old_path / "data")
                except FileNotFoundError:
                    pass
            with stream_source.open(relative) as stream, target.open("xb") as handle:
                remaining = limit
                while chunk := stream.read(min(1024 * 1024, remaining + 1)):
                    if len(chunk) > remaining:
                        raise PackError(f"Size limit exceeded: {relative}")
                    handle.write(chunk)
                    remaining -= len(chunk)
                handle.flush()
                os.fsync(handle.fileno())

        try:
            selection = Selection(catalog, roots, folder, obtain)
            if command == "remove" and identifiers[0] in selection.ids:
                raise PackError(f"Pack is required by another selection: {identifiers[0]}")
            for name, raw in ((INDEX, catalog.index), (SUMS, catalog.sums)):
                with (staging / name).open("xb") as handle:
                    handle.write(raw)
                    handle.flush()
                    os.fsync(handle.fileno())
            _while_shared(lambda: staging.rename(versions / generation), 1.0)
            receipt = {"generation": generation, "pin": catalog.pin, "roots": roots, "ids": selection.ids,
                       "source": current["source"] if command == "remove" else source.location}
            write_receipt(self.root / "state.json", {"current": receipt, "previous": current})
        finally:
            self._discard(staging)
        self._prune([receipt, current])
        return {"ok": True, "changed": True, "release": catalog.pin, "installed": len(selection.ids)}

    def _prune(self, receipts):
        versions = self.root / "versions"
        if not versions.exists():
            return
        plain_path(versions, directory=True)
        keep = {receipt["generation"] for receipt in receipts if isinstance(receipt, dict) and "generation" in receipt}
        for path in versions.iterdir():
            if GENERATION.fullmatch(path.name.removeprefix(".stage-")) and path.name not in keep:
                self._discard(path)

    def _discard(self, path):
        try:
            info = path.lstat()
        except FileNotFoundError:
            return
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            return
        if not self.keep_snapshots:
            shutil.rmtree(path, ignore_errors=True)
            return
        archive = self.root / "retained-versions"
        archive.mkdir(mode=0o700, exist_ok=True)
        plain_path(archive, directory=True)
        try:
            rename_exclusive(path, archive / path.name)
        except FileExistsError:
            rename_exclusive(path, archive / f"{path.name}-{uuid4().hex}")
