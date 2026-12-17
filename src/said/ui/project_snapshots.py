"""Local immutable project snapshots. External media remains linked."""
import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path

from said.core.jobs import atomic_new, write_receipt, rename_exclusive
from said.core.provenance import hash_file, hash_json
from .workspaces import plain, local_path, document

SCHEMA = "said.project.snapshot.v1"


AUTO_BYTES = 128 * 1024**2


class BackupBudget:
    """Count new object and index payloads across all mounted libraries."""
    def __init__(self, limit=None):
        self.limit = limit
        self.total = 0
        self.seen = set()
        self.volumes = {}

    def check_space(self):
        for root, size in self.volumes.values():
            if size > shutil.disk_usage(root).free:
                import errno
                raise OSError(errno.ENOSPC,"Backup storage full")

    def charge(self, path, size):
        if path in self.seen or path.exists():
            return
        self.seen.add(path)
        self.total += size
        if self.limit is not None and self.total > self.limit:
            raise ValueError("Backup size changed")

    def estimate(self, folder):
        before = self.total
        vault = local_path(folder.parent, ".said-history")
        stored = {}
        for path in _paths(folder):
            name = path.relative_to(folder).as_posix()
            size = path.stat().st_size
            if size < BLOCK:
                digest = stored[name] = hash_file(path)
                self.charge(local_path(vault,"objects/"+digest[:2]+"/"+digest),size)
                continue
            check = hashlib.sha256()
            pending = {}
            map_hash = hashlib.sha256()
            with path.open("rb") as stream:
                for raw in iter(lambda: stream.read(BLOCK), b""):
                    check.update(raw)
                    key = hashlib.sha256(raw).hexdigest()
                    map_hash.update(bytes.fromhex(key))
                    block = local_path(vault,"blocks/"+key[:2]+"/"+key)
                    if block not in self.seen and block not in pending and not block.exists():
                        pending[block] = len(_pack(raw))
            digest = check.hexdigest()
            if local_path(vault,"objects/"+digest[:2]+"/"+digest).exists():
                stored[name] = digest
                continue
            stored[name] = {"sha256":digest,"map":map_hash.hexdigest(),"size":size}
            index = local_path(vault,"maps/"+digest[:2]+"/"+digest)
            if index.exists() and pending:
                raise ValueError("Missing backup blocks")
            for block, length in pending.items():
                self.charge(block,length)
            self.charge(index,32*((size+BLOCK-1)//BLOCK))
        _manifest(vault, _owner(folder), stored, self, publish=False)
        device = folder.stat().st_dev
        _,used = self.volumes.get(device,(folder,0))
        self.volumes[device] = folder,used+self.total-before


def _paths(folder):
    def fail(error):
        raise error
    for parent, directories, names in os.walk(plain(folder), onerror=fail):
        directories.sort()
        for name in directories:
            plain(Path(parent) / name)
        for name in sorted(names):
            if name in (".said-project.guard",".said-project.lock",".episode-run.lock"):
                continue
            path = plain(Path(parent) / name)
            if not path.is_file() or name.endswith(".part"):
                raise ValueError("Project busy")
            yield path


def _generation(folder, contents=None):
    """Fingerprint path and file generations, keeping only one digest per project."""
    from said.review.files import _identity
    state = hashlib.sha256()
    for path in _paths(folder):
        name = path.relative_to(folder).as_posix()
        before = _identity(path.stat())
        if contents is not None:
            contents[name] = hash_file(path)
            if _identity(path.stat()) != before:
                raise ValueError("Changed project")
        state.update(json.dumps([name, before], separators=(",", ":")).encode())
    return state.digest()


def _files(folder):
    result = {p.relative_to(folder).as_posix():hash_file(p) for p in _paths(folder)}
    if "start.json" not in result:
        raise ValueError("Missing start")
    return result


def _copy(source, target, digest):
    def stage(tmp):
        with source.open("rb") as src, tmp.open("xb") as dst:
            shutil.copyfileobj(src, dst, 1024*1024)
            dst.flush()
            os.fsync(dst.fileno())
        if hash_file(tmp) != digest:
            raise ValueError("Changed file")
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        try:
            atomic_new(target, stage)
        except FileExistsError:
            pass
    if hash_file(plain(target)) != digest:
        raise ValueError("Damaged snapshot")


# A small edit should cost one block, not a second copy of an entire film.
BLOCK = 4 * 1024**2
CHUNK_SCHEMA = "said.project.snapshot.v2"


def _pack(raw):
    import zlib
    # Avoid compressing an entire already-compressed block for negligible gains.
    sample = raw[:65536]
    if len(zlib.compress(sample, 1)) < .97 * len(sample):
        compressed = zlib.compress(raw, 1)
        if len(compressed) < .97 * len(raw):
            return b"Z" + compressed
    return b"R" + raw


def _block(vault, key):
    import zlib
    from ..review.files import read_stable_bytes
    path = local_path(vault, "blocks/"+key[:2]+"/"+key)
    encoded = read_stable_bytes(path, limit=BLOCK+1)
    if encoded[:1] == b"Z":
        try:
            stream = zlib.decompressobj()
            raw = stream.decompress(encoded[1:], BLOCK+1)
        except zlib.error as exc:
            raise ValueError("Invalid compressed block") from exc
        if not stream.eof or stream.unused_data or stream.unconsumed_tail:
            raise ValueError("Incomplete or oversized block")
    elif encoded[:1] == b"R":
        raw = encoded[1:]
    else:
        raise ValueError("Unknown block type")
    if not 0 < len(raw) <= BLOCK or hashlib.sha256(raw).hexdigest() != key:
        raise ValueError("Damaged snapshot block")
    return raw


def _save_file(vault, source, digest, budget=None):
    target = local_path(vault, "objects/"+digest[:2]+"/"+digest)
    if target.exists() or source.stat().st_size < BLOCK:
        if budget:
            budget.charge(target,source.stat().st_size)
        _copy(source, target, digest)
        return digest
    index = local_path(vault, "maps/"+digest[:2]+"/"+digest)
    index.parent.mkdir(parents=True, exist_ok=True)
    def write(tmp):
        with source.open("rb") as f, tmp.open("xb") as out:
            check = hashlib.sha256()
            for raw in iter(lambda: f.read(BLOCK), b""):
                check.update(raw)
                key = hashlib.sha256(raw).hexdigest()
                path = local_path(vault, "blocks/"+key[:2]+"/"+key)
                if not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    def put(part):
                        with part.open("xb") as dst:
                            packed = _pack(raw)
                            if budget:
                                budget.charge(path,len(packed))
                            dst.write(packed)
                            dst.flush()
                            os.fsync(dst.fileno())
                    try:
                        atomic_new(path, put)
                    except FileExistsError:
                        pass
                out.write(bytes.fromhex(key))
            if check.hexdigest() != digest:
                raise ValueError("Changed file")
            out.flush()
            os.fsync(out.fileno())
    if not index.exists():
        if budget:
            budget.charge(index,32*((source.stat().st_size+BLOCK-1)//BLOCK))
        try:
            atomic_new(index, write)
        except FileExistsError:
            pass
    entry = {"sha256":digest,"map":hash_file(index),"size":source.stat().st_size}
    _stream(vault, entry)
    return entry


def _stream(vault, entry, dst=None):
    digest, size = entry["sha256"], entry.get("size")
    index = local_path(vault, "maps/"+digest[:2]+"/"+digest)
    if (type(size) is not int or size < BLOCK or not index.is_file()
            or index.stat().st_size != ((size+BLOCK-1)//BLOCK)*32 or hash_file(index) != entry.get("map")):
        raise ValueError("Invalid snapshot map")
    check = hashlib.sha256()
    with index.open("rb") as f:
        for pos in range(0, size, BLOCK):
            key = f.read(32)
            if len(key) != 32:
                raise ValueError("Short snapshot map")
            raw = _block(vault, key.hex())
            if len(raw) != min(size-pos, BLOCK):
                raise ValueError("Wrong block size")
            check.update(raw)
            if dst is not None:
                dst.write(raw)
    if check.hexdigest() != digest:
        raise ValueError("Damaged snapshot")


def _owner(folder):
    from .project_locations import Locations
    return Locations.identity(folder) or folder.name


PAGED_SCHEMA = "said.project.snapshot.v3"


def _manifest(vault, owner, stored, budget, *, publish):
    """Plan and publish the same bytes. Publish the root only after every page verifies."""
    from .workspaces import DOCUMENT_LIMIT

    def encode(record):
        return json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()

    def save(relative, raw):
        if len(raw) > DOCUMENT_LIMIT:
            raise ValueError("Snapshot index too large")
        path = local_path(vault, relative)
        if budget:
            budget.charge(path, len(raw))
        if not publish:
            return
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            def write(tmp):
                with tmp.open("xb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
            try:
                atomic_new(path, write)
            except FileExistsError:
                pass

    schema = CHUNK_SCHEMA if any(isinstance(v,dict) for v in stored.values()) else SCHEMA
    record = {"schema":schema,"project":owner,"files":stored}
    if "start.json" not in stored:
        raise ValueError("Missing start")
    pin = hash_json(record)
    previous = local_path(vault, owner+"/"+pin+".said")
    # An older writer could publish indented JSON too large for its own reader.
    # Preserve that file but use a different, paged root for this retry.
    if len(encode(record)) > DOCUMENT_LIMIT or (
            previous.exists() and previous.stat().st_size > DOCUMENT_LIMIT):
        pages = []
        def emit(files):
            raw = encode(files)
            if len(raw) > DOCUMENT_LIMIT:
                if len(files) < 2:
                    raise ValueError("Snapshot entry too large")
                keys = list(files)
                middle = len(keys)//2
                emit({k:files[k] for k in keys[:middle]})
                emit({k:files[k] for k in keys[middle:]})
                return
            digest = hashlib.sha256(raw).hexdigest()
            relative = "pages/"+digest[:2]+"/"+digest
            save(relative, raw)
            if publish and hash_file(local_path(vault, relative)) != digest:
                raise ValueError("Damaged snapshot page")
            pages.append(digest)
        emit(dict(sorted(stored.items())))
        record = {"schema":PAGED_SCHEMA,"project":owner,"pages":pages}
        pin = hash_json(record)
    save(owner+"/"+pin+".said", encode(record))
    return pin


def snapshot(folder, budget=None, *, generations=None):
    vault = local_path(folder.parent, ".said-history")
    entries = _files(folder)
    stored = {name:_save_file(vault,local_path(folder,name),digest,budget) for name,digest in entries.items()}
    final = {}
    generation = _generation(folder, final)
    if generations is not None:
        generations[folder] = generation
    if entries != final:
        raise ValueError("Changed project")
    pin = _manifest(vault, _owner(folder), stored, budget, publish=True)
    if read_snapshot(folder,pin) != stored:
        raise ValueError("Invalid snapshot")
    return {"pin":pin,"count":len(entries)}


def read_snapshot(folder,pin):
    if not isinstance(pin,str) or len(pin)!=64 or any(c not in "0123456789abcdef" for c in pin):
        raise ValueError
    vault = local_path(folder.parent, ".said-history")
    record = document(vault, _owner(folder)+"/"+pin+".said")
    if not isinstance(record,dict):
        raise ValueError
    record.pop("written_at",None)
    if hash_json(record)!=pin or record.get("project")!=_owner(folder):
        raise ValueError
    if record.get("schema") == PAGED_SCHEMA:
        from .workspaces import DOCUMENT_LIMIT
        from ..review.files import read_stable_bytes
        files = {}
        if not isinstance(record.get("pages"), list):
            raise ValueError("Invalid snapshot pages")
        for digest in record["pages"]:
            if not isinstance(digest,str) or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("Invalid snapshot page")
            raw = read_stable_bytes(local_path(vault,"pages/"+digest[:2]+"/"+digest), limit=DOCUMENT_LIMIT)
            if hashlib.sha256(raw).hexdigest()!=digest:
                raise ValueError("Damaged snapshot page")
            page = json.loads(raw)
            if not isinstance(page,dict) or not files.keys().isdisjoint(page):
                raise ValueError("Invalid snapshot page")
            files.update(page)
    elif record.get("schema") in (SCHEMA,CHUNK_SCHEMA):
        files = record.get("files")
    else:
        raise ValueError
    if not isinstance(files,dict) or "start.json" not in files:
        raise ValueError
    return files


def history(folder):
    directory = local_path(folder.parent, ".said-history/"+_owner(folder))
    if not directory.is_dir():
        return []
    import re
    files = [plain(p) for p in directory.iterdir() if re.fullmatch("[0-9a-f]{64}[.]said",p.name)]
    return [{"pin":file.stem,"time":int(file.stat().st_mtime)}
            for file in sorted(files,key=lambda p:p.stat().st_mtime,reverse=True)[:50]]


def recover(folder, pin, parent):
    entries = read_snapshot(folder,pin)
    parent = plain(Path(parent))
    if not parent.is_dir() or parent.is_relative_to(folder) or parent.is_relative_to(folder.parent / ".said-history"):
        raise ValueError
    destination = local_path(parent,folder.name)
    if destination.exists():
        raise ValueError
    staging = local_path(parent,".recover-"+uuid.uuid4().hex)
    sources = []
    vault = local_path(folder.parent, ".said-history")
    expected = {}
    for name,entry in entries.items():
        digest = entry.get("sha256") if isinstance(entry,dict) else entry
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError
        expected[name] = digest
        if isinstance(entry,dict):
            sources.append((entry,local_path(staging,name),digest))
            continue
        source = local_path(folder.parent,".said-history/objects/"+digest[:2]+"/"+digest)
        if hash_file(source) != digest:
            raise ValueError("Damaged snapshot")
        sources.append((source,local_path(staging,name),digest))
    staging.mkdir()
    try:
        for source,target,digest in sources:
            if isinstance(source, dict):
                target.parent.mkdir(parents=True,exist_ok=True)
                with target.open("xb") as dst:
                    _stream(vault,source,dst)
                    dst.flush()
                    os.fsync(dst.fileno())
            else:
                _copy(source,target,digest)
        if _files(staging)!=expected:
            raise ValueError
        rename_exclusive(staging,destination)
    except Exception:
        if staging.is_dir():
            shutil.rmtree(staging)
        raise
    return {"count":len(entries)}
