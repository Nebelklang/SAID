"""Bind local Wwise picks to one checked bank, scan and immutable review."""

import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

from said.core.model_setup import _local_path
from said.core.provenance import hash_bytes
from said.game import wwise_overlay as ww
from said.ui import disc_session
from said.ui.games import GameUnavailable


def sources(census):
    return [
        {"name": r["path"], "id": hash_bytes(r["path"].encode())}
        for r in census["containers"]
        if r["kind"] == "wwise_bank" and r["path"].lower().endswith(".bnk")
    ]


def _info(root, bank):
    if (
        not bank.is_relative_to(root)
        or bank.resolve(strict=True) != bank
        or ".." in bank.parts
    ):
        raise ValueError("Invalid bank")
    for folder in bank.parents:
        choices = [
            p for p in folder.iterdir() if p.name.lower() in ww.wwise_assets.INFO_NAMES
        ]
        if choices:
            if len(choices) != 1:
                raise ValueError("Ambiguous metadata")
            return choices[0]
        if folder == root:
            break
    raise ValueError("Missing metadata")


def _pin(report):
    return hash_bytes((report["bank_sha256"] + report["info_sha256"]).encode())


def action(catalog, game_id, data):
    catalog.require_available(game_id)
    game = catalog.games[game_id]
    scan, result = catalog._ready_scan(game)
    if catalog.read_only or not isinstance(data, dict):
        raise ValueError("Unavailable")
    banks = sources(result["survey"])
    if data == {"action": "sources"}:
        return {"sources": banks}
    source = next((x for x in banks if x["id"] == data.get("source")), None)
    if not source:
        raise ValueError("Unknown bank")
    bank = game.root / source["name"]
    info = _info(game.root, bank)
    args = SimpleNamespace(
        bank=bank,
        info=info,
        replace=[],
        adapt_wav=False,
        offset=0,
        limit=100,
        revision=None,
        out=None,
    )
    method = data.get("action")
    if method == "list" and data.keys() - {"id", "query"} == {
        "action",
        "source",
        "offset",
    }:
        args.query = data.get("query", "")
        if "id" in data:
            if (
                "query" in data
                or type(data["id"]) is not int
                or not 0 < data["id"] <= 0xFFFFFFFF
                or data["offset"] != 0
            ):
                raise ValueError("Invalid media ID")
            args.query = str(data["id"])
        args.offset = data["offset"]
        if (
            type(args.offset) is not int
            or not 0 <= args.offset < ww.wwise_assets.MAX_ENTRIES
        ):
            raise ValueError("Bad offset")
        args.limit = 30
        report = ww.run(args)
        return {
            "pin": _pin(report),
            "scan": scan,
            "count": report["match_count"],
            "entries": report["entries"],
        }
    choosing = method == "pick"
    fields = {"action", "source", "scan", "pin", "token"} | (
        {"id", "adapt"} if choosing else {"revision"}
    )
    if (
        method not in ("pick", "pack")
        or data.keys() != fields
        or not catalog.work
        or type(data["scan"]) is not int
        or data["scan"] != scan
        or not isinstance(data["token"], str)
        or not isinstance(data["pin"], str)
    ):
        raise ValueError("Invalid selection")
    binding = (scan, source["id"], data["pin"])
    token = data["token"]
    folder = catalog.work
    with folder.guard:
        lock = folder.locks.setdefault(game_id, threading.Lock())
    if not lock.acquire(blocking=False):
        raise GameUnavailable("gamePackageBusy")
    try:
        paths = {}
        previous = None
        if token or not choosing:
            bound, paths, previous = game.wwise_reviews[token]
            if binding != bound:
                raise ValueError("Wrong selection")
            paths = paths.copy()
            args.adapt_wav = previous["adapt_wav"]
        if choosing:
            key = data["id"]
            if (
                type(key) is not int
                or not 0 < key <= 0xFFFFFFFF
                or type(data["adapt"]) is not bool
                or (previous and data["adapt"] != args.adapt_wav)
            ):
                raise ValueError("Invalid choice")
            args.adapt_wav = data["adapt"]
            chosen = disc_session.choose("xa")
            if not chosen:
                return {"cancelled": True}
            paths[key] = Path(_local_path(chosen))
        elif data["revision"] != previous["revision"]:
            raise ValueError("Invalid review")
        catalog.require_available(game_id)
        if catalog._ready_scan(game)[0] != scan or _info(game.root, bank) != info:
            raise ValueError("Scan changed")
        args.replace = [f"{k}={p}" for k, p in paths.items()]
        if choosing:
            report = ww.run(args)
            if _pin(report) != data["pin"]:
                raise ValueError("Bank changed")
            if previous:
                old = {row["id"]: row for row in previous["entries"]}
                if any(
                    row["id"] != key and old[row["id"]] != row
                    for row in report["entries"]
                ):
                    raise ValueError("Previous take changed")
            ticket = uuid.uuid4().hex
            if len(game.wwise_reviews) >= 32:
                game.wwise_reviews.pop(next(iter(game.wwise_reviews)))
            game.wwise_reviews[ticket] = (binding, paths, report)
            return {
                "token": ticket,
                "revision": report["revision"],
                "entries": [
                    dict(row, name=paths[row["id"]].name) for row in report["entries"]
                ],
            }
        args.revision = previous["revision"]
        dest = folder._path(game_id, "wwise", uuid.uuid4().hex)
        dest.mkdir(parents=True, exist_ok=False)
        args.out = dest / bank.name
        with game.lock:
            if game.scan != scan or game.state != "ready" or not game.available:
                raise ValueError("Scan changed")
            exported = ww.run(args)
        del game.wwise_reviews[token]
        return {
            "path": str(args.out),
            "sha256": exported["output_sha256"],
            "runtime": exported["runtime"],
        }
    finally:
        lock.release()
