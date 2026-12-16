"""Atomic, version-checked local snapshots of a workspace's comparison."""
from contextlib import closing
import hashlib
import json
import sqlite3

from .workspaces import local_path

BLOCK = 2 * 1024**2


def _path(server, key):
    projects = server.browser_projects
    ws = server.workspaces.get(key)
    if (not projects or server.retiring.is_set() or not ws or projects.read_only
            or ws.read_only or ws.kind != "project"):
        raise ValueError
    identity = hashlib.sha256((key+"\0"+str(ws.root.resolve())).encode()).hexdigest()
    return local_path(projects.root.parent, "mix-"+identity+".sqlite3")


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _manifest(db):
    row = db.execute("SELECT digest,body FROM manifest WHERE id=1").fetchone()
    if not row:
        return "", []
    if _hash(row[1]) != row[0]:
        raise ValueError
    return row[0], json.loads(row[1])


def _save(db, stream, size, prior):
    prefix = stream.read(4)
    length = int.from_bytes(prefix, "big")
    if len(prefix) != 4 or not 0 < length <= min(size-4, 4000000):
        raise ValueError
    items = json.loads(stream.read(length))
    if not isinstance(items, list) or not items:
        raise ValueError
    remaining = size-4-length
    verified = set()
    known = {entry[3]:entry for entry in prior}
    entries, seen = [], set()
    for name, mime, count, ref in items:
        if (not isinstance(name, str) or not name or name in seen or not isinstance(mime, str)
                or type(count) is not int or count <= 0):
            raise ValueError
        seen.add(name)
        if ref:
            if known[ref][2] != count:
                raise ValueError
            entries.append([name,mime,count,ref])
            continue
        remaining -= count
        if remaining < 0:
            raise ValueError
        chunks = []
        left = count
        while left:
            piece = stream.read(min(BLOCK,left))
            if len(piece) != min(BLOCK,left):
                raise ValueError
            digest = _hash(piece)
            if digest not in verified:
                existing = db.execute("SELECT data FROM chunks WHERE digest=?", (digest,)).fetchone()
                if not existing or existing[0] != piece:
                    db.execute("INSERT OR REPLACE INTO chunks VALUES (?,?)", (digest,piece))
                verified.add(digest)
            chunks.append(digest)
            left -= len(piece)
        ref = _hash("".join(chunks).encode())
        db.executemany("INSERT OR REPLACE INTO parts VALUES (?,?,?)",
                       ((ref,i,d) for i,d in enumerate(chunks)))
        entries.append([name,mime,count,ref])
    if remaining:
        raise ValueError
    body = json.dumps(entries,ensure_ascii=False,separators=(",",":")).encode()
    revision = _hash(body)
    db.execute("INSERT OR REPLACE INTO manifest VALUES (1,?,?)", (revision,body))
    db.execute("DELETE FROM snapshot")
    db.execute("CREATE TEMP TABLE active(ref TEXT PRIMARY KEY)")
    db.executemany("INSERT OR IGNORE INTO active VALUES (?)", ((e[3],) for e in entries))
    db.execute("DELETE FROM parts WHERE ref NOT IN (SELECT ref FROM active)")
    db.execute("DELETE FROM chunks WHERE digest NOT IN (SELECT digest FROM parts)")
    return revision


class _Reader:
    def __init__(self, db, ref):
        self.db = db
        self.index = -1
        self.digests = [row[0] for row in db.execute(
            "SELECT digest FROM parts WHERE ref=? ORDER BY seq", (ref,))]
        if _hash("".join(self.digests).encode()) != ref:
            raise ValueError

    def seek(self, offset):
        self.offset = offset

    def read(self, size):
        index, start = divmod(self.offset, BLOCK)
        if index != self.index:
            if index >= len(self.digests):
                raise OSError("mix_offset")
            digest = self.digests[index]
            row = self.db.execute("SELECT data FROM chunks WHERE digest=?", (digest,)).fetchone()
            if not row or _hash(row[0]) != digest:
                raise OSError("mix_block")
            self.index, self.data = index, row[0]
        piece = self.data[start:start+size]
        self.offset += len(piece)
        return piece


def media(handler, query):
    try:
        path = _path(handler.server, query["workspace"][0])
        if not path.exists():
            return handler.deny()
        # A first read after a crash may need SQLite to roll back a hot journal.
        # Never create a missing database or permit application writes here.
        with closing(sqlite3.connect(path.as_uri()+"?mode=rw", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            _, entries = _manifest(db)
            ref = query["file"][0]
            entry = next(e for e in entries if e[3] == ref)
            mime = entry[1] if entry[1] in {
                "video/mp4","video/webm","video/ogg","audio/wav","audio/mp4",
                "audio/mpeg","audio/ogg","audio/flac","audio/webm","audio/x-wav"
            } else "application/octet-stream"
            handler.stream_preview(_Reader(db,ref),entry[2],mime)
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, StopIteration, IndexError):
        handler.deny()


def handle(handler, size):
    if not size:
        return handler.deny()
    try:
        meta = json.loads(handler.one_header("X-SAID-Clip") or "{}")
        path = _path(handler.server,meta["workspace"])
        action = meta["action"]
        if action in ("load","remove"):
            if size != 1 or handler.rfile.read(1) != b"0":
                return handler.deny()
            if not path.exists():
                return handler.json({"revision":""})
        with closing(sqlite3.connect(path, timeout=3)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA auto_vacuum=FULL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS snapshot(id INTEGER PRIMARY KEY, digest TEXT, data BLOB)")
            db.execute("CREATE TABLE IF NOT EXISTS manifest(id INTEGER PRIMARY KEY, digest TEXT, body BLOB)")
            db.execute("CREATE TABLE IF NOT EXISTS chunks(digest TEXT PRIMARY KEY, data BLOB)")
            db.execute("CREATE TABLE IF NOT EXISTS parts(ref TEXT,seq INTEGER,digest TEXT, PRIMARY KEY(ref,seq))")
            rev, entries = _manifest(db)
            row = db.execute("SELECT digest,length(data) FROM snapshot WHERE id=1").fetchone()
            if row:
                rev = row[0]
            if action == "load":
                if not row:
                    return handler.json({"revision":rev,"media":entries})
                # Read pre-streaming snapshots until the next successful save.
                with db.blobopen("snapshot","data",1,readonly=True) as blob:
                    check = hashlib.sha256()
                    while block := blob.read(BLOCK):
                        check.update(block)
                    if check.hexdigest() != rev:
                        raise ValueError
                    blob.seek(0)
                    handler.headers_for(200,"application/octet-stream",row[1],{"X-SAID-Mix":rev})
                    while block := blob.read(BLOCK):
                        handler.wfile.write(block)
                return
            if rev != meta["revision"]:
                return handler.json({"error":"mix_conflict"},409)
            if action == "remove":
                for table in ("snapshot","manifest","parts","chunks"):
                    db.execute("DELETE FROM "+table)
                db.commit()
                db.execute("VACUUM")
                return handler.json({"revision":""})
            if action != "save":
                return handler.deny()
            rev = _save(db,handler.rfile,size,entries)
            saved = _manifest(db)[1]
            db.commit()
            return handler.json({"revision":rev,"media":saved})
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError):
        return handler.json({"error":"mix_storage_failed"},422)
