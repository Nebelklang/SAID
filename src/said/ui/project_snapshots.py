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
        self.members = set()
        self.expected = None
        self.fingerprints = {}
        self.excluded = frozenset()

    @classmethod
    def for_switch(cls, limit, plan):
        budget = cls(limit)
        budget.expected = getattr(plan, "members", None)
        budget.fingerprints = dict(getattr(plan, "fingerprints", {}))
        budget.excluded = getattr(plan, "excluded", frozenset())
        return budget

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
        alignment = _alignment(folder)
        for path in _paths(folder):
            name = path.relative_to(folder).as_posix()
            size = path.stat().st_size
            if size < BLOCK:
                digest = stored[name] = hash_file(path)
                self.charge(local_path(vault,"objects/"+digest[:2]+"/"+digest),size)
                continue
            lead = alignment(name,path,size)
            check = hashlib.sha256()
            pending = {}
            map_hash = hashlib.sha256()
            with path.open("rb") as stream:
                for raw in _chunks(stream, lead):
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
            if lead:
                stored[name]["lead"] = lead
            index = _index(vault,digest,lead)
            if index.exists() and pending:
                raise ValueError("Missing backup blocks")
            for block, length in pending.items():
                self.charge(block,length)
            self.charge(index,32*_count(size,lead))
        # Index alignment and compression may change without changing the source.
        self.fingerprints[folder] = hash_json({name:value["sha256"] if isinstance(value,dict) else value
                                               for name,value in stored.items()})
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


SHIFT_SCHEMA = "said.project.snapshot.v4"


def _chunks(stream, lead):
    if lead:
        yield stream.read(lead)
    yield from iter(lambda: stream.read(BLOCK), b"")


def _count(size, lead):
    return int(bool(lead)) + (size-lead+BLOCK-1)//BLOCK


def _index(vault, digest, lead):
    namespace = "maps" if not lead else "shift-maps/"+str(lead)
    return local_path(vault,namespace+"/"+digest[:2]+"/"+digest)


def _alignment(folder):
    """Reuse the previous block grid only when actual file bytes match it."""
    previous = None
    vault = local_path(folder.parent, ".said-history")
    def choose(name, path, size):
        nonlocal previous
        if size < 2*BLOCK:
            return 0
        if previous is None:
            previous = {}
            try:
                owner = _owner(folder)
                versions = _history(vault,owner,1)
                if versions:
                    previous = _read_manifest(vault,owner,versions[0]["pin"])
            except (ValueError,OSError,TypeError,KeyError,AttributeError):
                # A bad historical manifest cannot authorize any block reuse.
                return 0
        entry = previous.get(name)
        if not isinstance(entry,dict) or type(entry.get("size")) is not int:
            return 0
        old = entry.get("lead",0)
        if type(old) is not int or not 0 <= old < BLOCK:
            return 0
        delta = size-entry["size"]
        if not delta:
            return old
        lead = (old+delta)%BLOCK
        digest = entry.get("sha256")
        if (lead==old or not isinstance(digest,str) or len(digest)!=64 or
                any(c not in "0123456789abcdef" for c in digest)):
            return old
        # Probe the previous grid, not the live pool. A neighbouring project
        # may add blocks between estimating the cost and writing the backup.
        try:
            index = _index(vault,digest,old)
            if hash_file(index)!=entry.get("map"):
                return old
            with index.open("rb") as refs, path.open("rb") as stream:
                refs.seek(32*int(bool(old)))
                for i in range(2):
                    key = refs.read(32)
                    shifted = old + delta + i*BLOCK
                    if len(key)!=32 or shifted<0 or shifted+BLOCK>size:
                        continue
                    stream.seek(old+i*BLOCK)
                    if hashlib.sha256(stream.read(BLOCK)).digest()==key:
                        return old
                    stream.seek(shifted)
                    if hashlib.sha256(stream.read(BLOCK)).digest()==key:
                        return lead
        except (OSError,ValueError,OverflowError):
            pass
        return old
    return choose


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


def _save_file(vault, source, digest, budget=None, lead=0):
    target = local_path(vault, "objects/"+digest[:2]+"/"+digest)
    if target.exists() or source.stat().st_size < BLOCK:
        if budget:
            budget.charge(target,source.stat().st_size)
        _copy(source, target, digest)
        return digest
    index = _index(vault,digest,lead)
    index.parent.mkdir(parents=True, exist_ok=True)
    def write(tmp):
        with source.open("rb") as f, tmp.open("xb") as out:
            check = hashlib.sha256()
            for raw in _chunks(f, lead):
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
            budget.charge(index,32*_count(source.stat().st_size,lead))
        try:
            atomic_new(index, write)
        except FileExistsError:
            pass
    entry = {"sha256":digest,"map":hash_file(index),"size":source.stat().st_size}
    if lead:
        entry["lead"] = lead
    _stream(vault, entry)
    return entry


def _stream(vault, entry, dst=None):
    digest, size = entry["sha256"], entry.get("size")
    lead = entry.get("lead",0)
    if type(lead) is not int or not 0 <= lead < BLOCK:
        raise ValueError("Invalid snapshot alignment")
    index = _index(vault,digest,lead)
    if (type(size) is not int or size < BLOCK or not index.is_file()
            or index.stat().st_size != _count(size,lead)*32 or hash_file(index) != entry.get("map")):
        raise ValueError("Invalid snapshot map")
    check = hashlib.sha256()
    with index.open("rb") as f:
        pos = 0
        for _ in range(_count(size,lead)):
            key = f.read(32)
            if len(key) != 32:
                raise ValueError("Short snapshot map")
            raw = _block(vault, key.hex())
            if len(raw) != (lead if lead and not pos else min(size-pos, BLOCK)):
                raise ValueError("Wrong block size")
            pos += len(raw)
            check.update(raw)
            if dst is not None:
                dst.write(raw)
    if check.hexdigest() != digest:
        raise ValueError("Damaged snapshot")


def _owner(folder):
    from .project_locations import Locations
    return Locations.identity(folder) or folder.name


PAGED_SCHEMA = "said.project.snapshot.v3"


def _save_bytes(vault, relative, raw, budget, publish):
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


def _manifest(vault, owner, stored, budget, *, publish):
    """Plan and publish the same bytes. Publish the root only after every page verifies."""
    from .workspaces import DOCUMENT_LIMIT

    def encode(record):
        return json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()

    def save(relative, raw):
        if len(raw) > DOCUMENT_LIMIT:
            raise ValueError("Snapshot index too large")
        _save_bytes(vault, relative, raw, budget, publish)

    schema = CHUNK_SCHEMA if any(isinstance(v,dict) for v in stored.values()) else SCHEMA
    shifted = any(isinstance(v,dict) and "lead" in v for v in stored.values())
    record = {"schema":SHIFT_SCHEMA if shifted else schema,"project":owner,"files":stored}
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
        record = {"schema":SHIFT_SCHEMA if shifted else PAGED_SCHEMA,"project":owner,"pages":pages}
        pin = hash_json(record)
    save(owner+"/"+pin+".said", encode(record))
    return pin


_PRINT_OBJECT_LIMIT = 128 << 20  # Per object, independent of total library size.


def _print_owner(key):
    if not isinstance(key, str) or len(key)!=32 or uuid.UUID(key).hex != key:
        raise ValueError("Invalid print ID")
    return "print-" + key


def _print_object(vault, digest):
    if not isinstance(digest,str) or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("Invalid print object")
    return local_path(vault,"objects/"+digest[:2]+"/"+digest)


def print_generation(root):
    from ..review.files import _identity
    state = []
    for suffix in ("", "-wal", "-journal"):
        path = local_path(root, "print.sqlite3"+suffix)
        if path.exists():
            meta = path.stat()
            if not path.is_file() or meta.st_nlink!=1:
                raise ValueError("Invalid print database")
            state.append((suffix,_identity(meta)))
    return state


def _check_print_pages(doc, files):
    def require(number, expected):
        actual = files.get(doc["id"]+"/page/"+str(number))
        if not actual or expected is not None and actual!=expected:
            raise ValueError("Missing or damaged print page")

    if "epub" in doc:
        require(0,doc["sha256"])
        artwork = list(doc.get("artwork",{}))
        for path, replacement in doc.get("replacements",{}).items():
            require(artwork.index(path)+1,replacement["sha256"])
    elif doc["pages"]:
        pins = doc.get("page_sha256")
        if pins is not None and len(pins)!=len(doc["pages"]):
            raise ValueError("Missing print page hashes")
        for i in range(len(doc["pages"])):
            # Legacy CBZ imports have only a digest of the original archive.
            require(i,pins[i] if pins else None if doc["name"].lower().endswith(".cbz") else doc["sha256"])
    for i, digest in doc.get("plates",{}).items():
        require(-1-int(i),digest)


def _check_medium(medium):
    if medium is not None and medium not in ("comic","manga","picturebook","book"):
        raise ValueError("Invalid book medium")


def _check_history_slot(slot):
    if type(slot) is not int or not 0 <= slot < 12:
        raise ValueError("Invalid book history slot")


def checkpoint_print(root, budget=None, *, publish=True):
    """One SQLite read transaction per library. Each page is an independent immutable object."""
    import sqlite3
    from contextlib import closing
    before = print_generation(root)
    if not before:
        return before
    if before[0][0]:
        raise ValueError("Missing print database")
    vault = local_path(root,".said-history")
    cost = budget.total if budget else 0
    def put(raw):
        if len(raw)>_PRINT_OBJECT_LIMIT:
            raise ValueError("Print object exceeds recovery limit")
        digest = hashlib.sha256(raw).hexdigest()
        path = _print_object(vault,digest)
        _save_bytes(vault, path.relative_to(vault).as_posix(), raw, budget, publish)
        if publish and hash_file(plain(path)) != digest:
            raise ValueError("Damaged print backup")
        return digest

    path = local_path(root,"print.sqlite3")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        seen = set()
        for key, in db.execute("SELECT id FROM drafts WHERE json_extract(body,'$.parent') IS NULL"):
            owner = _print_owner(key)
            if budget is not None:
                budget.members.add(("print",root,key))
            medium = db.execute("SELECT medium FROM shelf_media WHERE id=?",(key,)).fetchone() if "shelf_media" in tables else None
            _check_medium(medium[0] if medium else None)
            meta = {"schema":"said.print.backup.v1","id":key,"medium":medium[0] if medium else None,"documents":[]}
            files = {}
            def collect(item, resource=None):
                _print_owner(item)
                if item in seen:
                    raise ValueError("Repeated print document")
                seen.add(item)
                row = db.execute("SELECT version,body FROM drafts WHERE id=?",(item,)).fetchone()
                if not row:
                    raise ValueError("Missing print document")
                version, body = row
                from said import print_studio as studio
                try:
                    doc = json.loads(body)
                    studio.validate(doc)
                    studio.check(doc["id"]==item and type(doc["version"]) is int and doc["version"]>0)
                except (KeyError,AttributeError,IndexError,TypeError) as exc:
                    raise ValueError("Invalid print document") from exc
                if (doc["version"]!=version or
                        (resource is not None and (doc.get("parent")!=key or doc.get("resource")!=resource or doc.get("children")))):
                    raise ValueError("Changed print document")
                # JSON object order determines the numbering of embedded EPUB artwork.
                files[item+"/body"] = put(body.encode())
                if item==key:
                    meta.update(name=doc["name"],version=version)
                meta["documents"].append(item)
                for n, raw in db.execute("SELECT number,data FROM pages WHERE id=?",(item,)):
                    files[item+"/page/"+str(n)] = put(raw)
                _check_print_pages(doc, files)
                if "print_history" in tables:
                    for history in db.execute("SELECT slot,version,cursor,plates,state FROM print_history WHERE id=?",(item,)):
                        _check_history_slot(history[0])
                        files[item+"/history/"+str(history[0])] = put(json.dumps(history,ensure_ascii=False).encode())
                for name, child in doc.get("children",{}).items():
                    collect(child,name)
            collect(key)
            files["start.json"] = put(json.dumps(meta,ensure_ascii=False).encode())
            if budget is not None:
                project = ("print",root,key)
                if not publish:
                    budget.fingerprints[project] = hash_json(files)
                elif project in budget.fingerprints and hash_json(files) != budget.fingerprints[project]:
                    raise ValueError("Book changed since backup estimate")
            pin = _manifest(vault,owner,files,budget,publish=publish)
            if publish and _read_manifest(vault,owner,pin)!=files:
                raise ValueError("Invalid print manifest")
        if len(seen)!=db.execute("SELECT count(*) FROM drafts").fetchone()[0]:
            raise ValueError("Unlinked print document")
    if before!=print_generation(root):
        raise ValueError("Changed print database")
    if budget and not publish:
        device = root.stat().st_dev
        _,used = budget.volumes.get(device,(root,0))
        budget.volumes[device] = root,used+budget.total-cost
    return before


def _print_read(vault, digest, limit=_PRINT_OBJECT_LIMIT):
    from ..review.files import read_stable_bytes
    raw = read_stable_bytes(_print_object(vault,digest),limit=limit)
    if hashlib.sha256(raw).hexdigest()!=digest:
        raise ValueError("Damaged print object")
    return raw


def print_history(root, key):
    vault = local_path(root,".said-history")
    return _history(vault,_print_owner(key))


def print_catalog(root, offset):
    if type(offset) is not int or offset<0:
        raise ValueError("Invalid backup page")
    vault = local_path(root,".said-history")
    candidates = []
    failed = 0
    if vault.is_dir():
        for directory in vault.glob("print-*"):
            try:
                key = directory.name[6:]
                for item in _history(vault,_print_owner(key),None):
                    candidates.append((item["time"],key,item["pin"]))
            except (OSError,ValueError):
                failed += 1
    candidates.sort(reverse=True)
    items = []
    for time, key, pin in candidates[offset:offset+25]:
        try:
            files = _read_manifest(vault,_print_owner(key),pin)
            record = json.loads(_print_read(vault,files["start.json"],1<<20))
            if record["id"]!=key or record["schema"]!="said.print.backup.v1":
                raise ValueError
            items.append(dict(key=key,pin=pin,time=time,name=record.get("name",key),version=record.get("version")))
        except (OSError, ValueError, TypeError, KeyError):
            failed += 1
    return dict(items=items,failed=failed,more=offset+25<len(candidates))


def restore_print(db, root, key, pin):
    """The caller owns one transaction. Never replace an existing ID."""
    from said import print_studio as studio
    vault = local_path(root,".said-history")
    files = _read_manifest(vault,_print_owner(key),pin)
    meta = json.loads(_print_read(vault,files.pop("start.json")))
    ids = meta["documents"]
    if (meta["schema"]!="said.print.backup.v1" or meta["id"]!=key or not isinstance(ids,list)
            or not ids or ids[0]!=key or len(set(ids))!=len(ids)):
        raise ValueError("Invalid book inventory")
    mapped = {}
    for old in ids:
        _print_owner(old)
        mapped[old] = uuid.uuid4().hex
    for old, new in mapped.items():
        doc = json.loads(_print_read(vault,files.pop(old+"/body")))
        studio.check(doc["id"]==old and type(doc["version"]) is int and doc["version"]>0)
        _check_print_pages(doc, files)
        doc["id"] = new
        if old==key:
            children = doc.get("children",{})
            studio.check(not doc.get("parent") and len(children)==len(ids)-1 and set(children.values())==set(ids[1:]))
            if children:
                doc["children"] = {path:mapped[i] for path,i in children.items()}
            doc["name"] = "Copy - " + doc["name"][-173:]
            parent = doc
        else:
            studio.check(doc["parent"]==key and children[doc["resource"]]==old and not doc.get("children"))
            doc["parent"] = mapped[key]
        studio.validate(doc)
        db.execute("INSERT INTO drafts VALUES(?,?,?,?)",(new,doc["name"],doc["version"],json.dumps(doc)))
    _check_medium(meta["medium"])
    if meta["medium"]:
        db.execute("INSERT INTO shelf_media VALUES(?,?)",(mapped[key],meta["medium"]))
    for label, digest in files.items():
        old, kind, number = label.split("/")
        index = int(number)
        if kind=="page":
            db.execute("INSERT INTO pages VALUES(?,?,?)",(mapped[old],index,_print_read(vault,digest)))
        else:
            studio.check(kind=="history")
            _check_history_slot(index)
            history = json.loads(_print_read(vault,digest))
            studio.check(len(history)==5 and history[0]==index)
            db.execute("INSERT INTO print_history VALUES(?,?,?,?,?,?)",(mapped[old],*history))
    return parent


def snapshot(folder, budget=None, *, generations=None):
    vault = local_path(folder.parent, ".said-history")
    entries = _files(folder)
    if budget is not None and folder in budget.fingerprints and hash_json(entries) != budget.fingerprints[folder]:
        raise ValueError("Project changed since backup estimate")
    alignment = _alignment(folder)
    stored = {}
    for name,digest in entries.items():
        path = local_path(folder,name)
        stored[name] = _save_file(vault,path,digest,budget,alignment(name,path,path.stat().st_size))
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
    return _read_manifest(local_path(folder.parent, ".said-history"), _owner(folder), pin)


def _read_manifest(vault, owner, pin):
    if not isinstance(pin,str) or len(pin)!=64 or any(c not in "0123456789abcdef" for c in pin):
        raise ValueError
    record = document(vault, owner+"/"+pin+".said")
    if not isinstance(record,dict):
        raise ValueError
    record.pop("written_at",None)
    if hash_json(record)!=pin or record.get("project")!=owner:
        raise ValueError
    if record.get("schema") == PAGED_SCHEMA or (record.get("schema")==SHIFT_SCHEMA and "pages" in record):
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
    elif record.get("schema") in (SCHEMA,CHUNK_SCHEMA,SHIFT_SCHEMA):
        files = record.get("files")
    else:
        raise ValueError
    if not isinstance(files,dict) or "start.json" not in files:
        raise ValueError
    return files


def history(folder):
    return _history(local_path(folder.parent, ".said-history"), _owner(folder))


def _history(vault, owner, limit=50):
    directory = local_path(vault, owner)
    if not directory.is_dir():
        return []
    import re
    files = [plain(p) for p in directory.iterdir() if re.fullmatch("[0-9a-f]{64}[.]said",p.name)]
    return [{"pin":file.stem,"time":int(file.stat().st_mtime)}
            for file in sorted(files,key=lambda p:p.stat().st_mtime,reverse=True)[:limit]]


def project_catalog(root, offset):
    """List backup owners without accessing potentially damaged projects."""
    from .project_create import _PROJECT_DIR
    if type(offset) is not int or offset < 0:
        raise ValueError("Invalid backup page")
    vault = local_path(root,".said-history")
    versions = []
    failed = 0
    if vault.is_dir():
        for directory in vault.iterdir():
            if not _PROJECT_DIR.fullmatch(directory.name):
                continue
            try:
                for item in _history(vault,directory.name,None):
                    versions.append((item["time"],directory.name,item["pin"]))
            except (OSError,ValueError):
                failed += 1
    versions.sort(reverse=True)
    items = []
    for time, owner, pin in versions[offset:offset+25]:
        try:
            files = _read_manifest(vault,owner,pin)
            items.append(dict(owner=owner,pin=pin,time=time,count=len(files)))
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            failed += 1
    return dict(items=items,more=offset+25<len(versions),failed=failed)


def recover(folder, pin, parent, *, from_catalog=False):
    if from_catalog:
        from .project_create import _PROJECT_DIR
        if not _PROJECT_DIR.fullmatch(folder.name):
            raise ValueError("Invalid snapshot owner")
        entries = _read_manifest(local_path(folder.parent,".said-history"), folder.name, pin)
    else:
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
