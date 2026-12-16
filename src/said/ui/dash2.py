"""Disc-session-bound XA edits. Browser requests carry handles, never local paths."""

import os
import uuid
from pathlib import Path
from types import SimpleNamespace

from said.core.model_setup import _local_path
from said.core.pack_catalog import plain_path
from said.game import dash2
from said.game.disc_psx import open_cue

from . import disc_session


def _resolve(session, workspace):
    disc = session.current
    binding = workspace.disc or {}
    if (
        not disc
        or not disc.psx
        or binding.get("profile_id") != dash2.PROFILE
        or binding.get("track_sha256") != disc.psx["hashes"]
        or binding.get("serial") != disc.psx["serial"]
        or workspace.read_only
        or workspace.kind != "project"
    ):
        raise ValueError("disc_changed")
    return disc


def _pick(session, workspace, disc, adapt):
    chosen = disc_session.choose("xa")
    if not chosen:
        return {"cancelled": True}
    path = Path(_local_path(chosen))
    if path.suffix.lower() != ".wav":
        raise ValueError("xa_wav")
    try:
        if adapt:
            info, _ = dash2.adapted_source(path)
            count, digest = info["count"], info["sha256"]
        else:
            info = None
            count, digest = dash2.master_info(path)
    except (ValueError, OSError) as exc:
        if str(exc) in ("xa_duration", "xa_format"):
            raise
        raise ValueError("xa_wav") from None
    token = uuid.uuid4().hex
    session.xa_files[token] = (workspace.id, disc.revision, path, digest, count, info)
    if len(session.xa_files) > 256:
        session.xa_files.pop(next(iter(session.xa_files)))
    return {
        "id": token,
        "name": path.name,
        "sha256": digest,
        "count": count,
        "adapt": info,
    }


def _preview(session, workspace, disc, rows, studio):
    session.xa_preview = None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 256:
        raise ValueError("xa_selection")
    ops, files, show = [], {}, []
    with open_cue(disc.path) as (track, profile):
        if profile != disc.psx:
            raise ValueError("disc_changed")
        streams = dash2._streams(track, profile)
        ranges = {}
        for row in rows:
            if not isinstance(row, dict) or set(row) - {"region"} != {
                "stream",
                "first",
                "id",
            }:
                raise ValueError("xa_selection")
            token, channel, start = row["id"], row["stream"], row["first"]
            item = session.xa_files.get(token) if isinstance(token, str) else None
            if (
                not item
                or item[:2] != (workspace.id, disc.revision)
                or type(start) is not int
                or start < 0
                or not isinstance(channel, str)
                or channel not in streams
            ):
                raise ValueError("xa_selection")
            _, _, path, digest, count, info = item
            if "region" in row:
                if channel not in ranges:
                    ranges[channel] = dash2._regions(track, streams[channel])
                if (
                    type(row["region"]) is not int
                    or (row["region"] < count if info else row["region"] != count)
                    or {"first": start, "count": row["region"]} not in ranges[channel]
                ):
                    raise ValueError("xa_selection")
                count = row["region"]
            lbas = streams[channel]["lbas"]
            if start + count > len(lbas):
                raise ValueError("xa_selection")
            name = token + ".wav"
            files[name] = (path, digest, count)
            ops.append(
                {
                    "stream": channel,
                    "first": start,
                    "count": count,
                    "wav": name,
                    "adapt": info is not None,
                    "sha256": digest,
                }
            )
            show.append(
                {
                    "name": path.name,
                    "stream": channel,
                    "first": start,
                    "count": count,
                    "adapt": info,
                    "first_lba": lbas[start],
                    "last_lba": lbas[start + count - 1],
                    "sha256": digest,
                }
            )
        patches = dash2._encode(
            track, streams, ops, lambda name: files[name][0], dash2._codec(studio)
        )
        payload, manifest = dash2._archive(track, profile, patches)
    token = uuid.uuid4().hex
    session.xa_preview = (workspace.id, disc.revision, token, files, payload, manifest)
    return {
        "review": token,
        "changes": show,
        "sectors": len(patches),
        "bytes": len(payload),
        "sha256": dash2.hash_bytes(payload),
    }


def _save(session, workspace, disc, token):
    pending = session.xa_preview
    if not pending or pending[:3] != (workspace.id, disc.revision, token):
        raise ValueError("xa_stale")
    session.xa_preview = None
    _, _, _, files, payload, manifest = pending
    disc.verify()
    for path, digest, count in files.values():
        _local_path(str(path))
        plain_path(path)
        if (
            dash2.hash_bytes(dash2.read_stable_bytes(path, limit=100 * 1024 * 1024))
            != digest
        ):
            raise ValueError("Master hash changed")
    directory = workspace.root / "mods"
    if directory.resolve().is_relative_to(disc.path.parent.resolve()):
        raise ValueError("xa_destination")
    plain_path(workspace.root, directory=True)
    directory.mkdir(exist_ok=True)
    plain_path(directory, directory=True)
    target = directory / ("dash2-" + dash2.hash_bytes(payload)[:16] + ".d2xp")
    if target.exists():
        plain_path(target)
        if dash2.read_stable_bytes(target, limit=len(payload)) != payload:
            raise ValueError("xa_destination")
        result = {"reused": True}
    else:
        result = {**dash2.publish(target, payload, manifest), "reused": False}
    digest = dash2.hash_bytes(payload)
    session.play_ticket = None
    session.xa_saved = (workspace.id, disc.revision, target, digest)
    return {**result, "file": str(target), "sha256": digest}


def action(session, workspace, data):
    if not session.lock.acquire(False):
        raise ValueError("disc_busy")
    try:
        disc = _resolve(session, workspace)
        studio = session.xa_studio or os.getenv("SAID_DASH2_STUDIO")
        if data == {"workspace": workspace.id, "action": "list"}:
            listing = dash2.run(
                SimpleNamespace(cue=disc.path, plan=None, studio=None, out=None)
            )
            if listing["source_track1_sha256"] != disc.psx["hashes"][0]:
                raise ValueError("disc_changed")
            if studio:
                try:
                    dash2.verified_codec(Path(studio))
                except ValueError:
                    studio = None
            return {
                **listing,
                "can_select_codec": session.picker,
                "revision": disc.revision,
                "can_pick": session.picker and bool(studio),
            }
        if (
            data.get("workspace") != workspace.id
            or data.get("revision") != disc.revision
            or not session.picker
        ):
            raise ValueError("disc_changed")
        keys = set(data) - {"workspace", "action", "revision"}
        if not keys and data.get("action") == "select_codec":
            chosen = disc_session.choose("xa_studio")
            if not chosen:
                return {"cancelled": True}
            path = Path(_local_path(chosen))
            if path.suffix.lower() != ".zip":
                raise ValueError("Unrecognized DASH2-Studio codec")
            dash2.verified_codec(path)
            session.xa_studio = path
            return {"verified": True}
        if (
            (keys == {"patch"} and data["action"] == "play_patch_check")
            or (not keys and data["action"] == "play_check")
            or (
                keys == {"ticket"}
                and data["action"] in ("play_original", "play_cancel", "play_patch")
            )
        ):
            from .dash2_play import play

            return play(
                session,
                workspace,
                disc,
                data["action"],
                data.get("ticket"),
                data.get("patch"),
            )
        if not studio:
            raise ValueError("Unrecognized DASH2-Studio codec")
        if (
            keys <= {"adapt"}
            and data["action"] == "pick"
            and type(data.get("adapt", False)) is bool
        ):
            return _pick(session, workspace, disc, data.get("adapt", False))
        if keys == {"rows"} and data["action"] == "preview":
            return _preview(
                session,
                workspace,
                disc,
                data["rows"],
                Path(studio),
            )
        if keys == {"review"} and data["action"] == "save":
            return _save(session, workspace, disc, data["review"])
        raise ValueError("xa_selection")
    finally:
        session.lock.release()
