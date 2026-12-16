"""Game-scoped IoStore actions. No client file paths or executable choices."""
import os
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

from said.core.provenance import hash_bytes
from said.game import iostore_chunks as io
from said.ui.games import GameUnavailable


def sources(census):
    return [{"id": hash_bytes(row["path"].encode()), "name": row["path"]}
            for row in census["containers"] if row["kind"] == "iostore_toc" and row.get("layout_state") == "layout"]


def action(catalog, game_id, data):
    game = catalog.games[game_id]
    catalog.require_available(game_id)
    scan, result = catalog._ready_scan(game)
    if data == {"action": "sources"} and not catalog.read_only:
        return {"sources": sources(result["survey"])}
    source = next((s for s in sources(result["survey"]) if s["id"] == data.get("source")), None)
    if not source or catalog.read_only:
        raise ValueError("Invalid source")
    toc = game.root / source["name"]
    if not toc.resolve(strict=True).is_relative_to(game.root) or io.is_linked(toc):
        raise ValueError("Invalid container")
    method = data.get("action")
    args = SimpleNamespace(toc=toc, offset=0, limit=100, chunk=[], out=None, work=None, retoc=None)
    if method == "list" and data.keys() - {"query"} == {"action", "source", "offset"}:
        args.query = data.get("query", "")
        if not isinstance(args.query, str) or len(args.query) > 200:
            raise ValueError("Invalid filter")
        args.offset = data["offset"]
        if type(args.offset) is not int or not 0 <= args.offset < 250000:
            raise ValueError("Bad offset")
        args.limit = 40
        return {**io.run(args), "scan": scan, "packer": bool(os.environ.get("SAID_RETOC"))}
    keys = {"action", "source", "scan", "pin", "ids"}
    if method == "pack":
        keys.add("revision")
    ids = data.get("ids")
    if (method not in ("extract", "preview", "pack") or data.keys() != keys or not catalog.work
            or type(data["scan"]) is not type(scan) or data["scan"] != scan
            or not isinstance(data["pin"], str) or not isinstance(ids, list) or not 1 <= len(ids) <= 256
            or any(not isinstance(key, str) or not io.KEY.fullmatch(key) for key in ids)
            or len(set(ids)) != len(ids) or (method == "pack" and not isinstance(data["revision"], str))):
        raise ValueError("Invalid selection")
    folder = catalog.work
    name = hash_bytes((source["id"] + data["pin"] + "".join(sorted(ids))).encode())[:32]
    with folder.guard:
        lock = folder.locks.setdefault(game_id, threading.Lock())
    if not lock.acquire(blocking=False):
        raise GameUnavailable("gamePackageBusy")
    try:
        job = folder._path(game_id, "iostore", name)
        work = folder._path(game_id, "iostore", name, "work")
        if method == "extract" and not work.exists():
            args.chunk, args.out = ids, work
            job.mkdir(parents=True, exist_ok=True)
            io.run(args, pin=data["pin"])
            return {"folder": str(work), "reused": False}
        args.work = work
        args.out = job / ("patch-" + uuid.uuid4().hex[:16])
        args.retoc = Path(os.environ.get("SAID_RETOC", ""))
        report = io.run(args, pin=data["pin"], selection=ids, preview=method != "pack",
                        expected=data.get("revision"))
        if method == "extract":
            return {"folder": str(work), "reused": True}
        if method == "preview":
            return report
        return {"folder": str(args.out), "changed": sorted(report["chunks"]), "verified": True}
    finally:
        lock.release()
