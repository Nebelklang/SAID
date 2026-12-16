"""Checked local PCSX-Redux cold boot for the original DASH 2 demo."""

import hashlib
import os
import subprocess
import time
import uuid
from pathlib import Path

from said.core.model_setup import _local_path
from said.core.pack_catalog import plain_path
from said.core.provenance import hash_file
from said.game.dash2 import PROFILE
from said.game.dash2_ppf import cue_view, overlay

RUNTIME = "867bc4dc8aa0922dd1a93a4e62be6ee4090e68b2ab7302d788a7b7ee51279cf2"
VERSION = "30169.20261102.2.x64"
TRACKS = (
    "4cb4344526c95aa6c1183ae286901af9d8f1e439cb03286c2fc39eb4bb39567b",
    "ce5509fad13f6210656c9d29fb536b47abe5f824467177652c91b5c500470c77",
)


def _runtime():
    if os.name != "nt" or not os.getenv("SAID_DASH2_STUDIO"):
        raise ValueError("play_runtime")
    root = (Path(os.environ["SAID_DASH2_STUDIO"]) / "data/tools/pcsx-redux").resolve(
        strict=True
    )
    _local_path(str(root))
    digest = hashlib.sha256()
    remaining = 110 * 1024 * 1024
    pending = [root]
    files = []
    while pending:
        for path in pending.pop().iterdir():
            if len(files) + len(pending) > 60:
                raise ValueError("play_runtime")
            if path.is_dir():
                plain_path(path, directory=True)
                if path.parent != root or path.name not in ("fonts", "i18n"):
                    raise ValueError("play_runtime")
                pending.append(path)
                continue
            remaining -= plain_path(path).st_size
            if remaining < 0:
                raise ValueError("play_runtime")
            files.append((path.relative_to(root).as_posix(), path))
    for name, path in sorted(files):
        digest.update(name.encode() + b"\0" + bytes.fromhex(hash_file(path)))
    if digest.hexdigest() != RUNTIME:
        raise ValueError("play_runtime")
    return root


def _check(disc, workspace):
    if (
        disc.psx["profile_id"] != PROFILE
        or tuple(disc.psx["hashes"]) != TRACKS
        or disc.psx["serial"] != "SLPS_021.09"
    ):
        raise ValueError("disc_changed")
    cue = Path(_local_path(str(disc.path)))
    home = workspace.root.resolve(strict=True)
    _local_path(str(home))
    if home.is_relative_to(cue.parent):
        raise ValueError("xa_destination")
    try:
        runtime = _runtime()
    except (OSError, ValueError):
        raise ValueError("play_runtime") from None
    if home.is_relative_to(runtime):
        raise ValueError("xa_destination")
    cue_pin = hash_file(cue)
    disc.verify()
    if hash_file(cue) != cue_pin:
        raise ValueError("disc_changed")
    return (workspace.id, disc.revision, cue, cue_pin, home, runtime)


def _spawn(command, home):
    env = {
        k: os.environ[k]
        for k in (
            "SystemRoot",
            "WINDIR",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
        )
        if k in os.environ
    }
    env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
    return subprocess.Popen(
        command,
        cwd=home,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def play(session, workspace, disc, action, ticket=None, patch=None):
    running = session.play_process
    if running is not None and running.poll() is None:
        raise ValueError("play_running")
    pending = session.play_ticket
    session.play_ticket = None
    if action == "play_cancel":
        if (
            not pending
            or pending[0] != ticket
            or pending[1][:2] != (workspace.id, disc.revision)
        ):
            raise ValueError("xa_stale")
        return {"cancelled": True}
    if action in ("play_check", "play_patch_check"):
        binding = _check(disc, workspace)
        saved = None
        if action == "play_patch_check":
            saved = session.xa_saved
            if (
                not saved
                or saved[:2] != binding[:2]
                or saved[3] != patch
                or saved[2].parent != workspace.root / "mods"
            ):
                raise ValueError("xa_stale")
            overlay(disc.path, saved[2], saved[3])
        token = uuid.uuid4().hex
        session.play_ticket = (token, binding, time.monotonic() + 120, saved)
        return {
            "ticket": token,
            "emulator": "PCSX-Redux " + VERSION,
            "serial": disc.psx["serial"],
            "mode": "patched" if saved else "original",
            "patch": saved[3] if saved else False,
            "rooms": [],
        }
    if (
        not pending
        or action != ("play_patch" if pending[3] else "play_original")
        or pending[0] != ticket
        or time.monotonic() > pending[2]
        or pending[1] != _check(disc, workspace)
    ):
        raise ValueError("xa_stale")
    _, _, cue, _, home, runtime = pending[1]
    saved = pending[3]
    if saved and saved != session.xa_saved:
        raise ValueError("xa_stale")
    ppf = overlay(cue, saved[2], saved[3]) if saved else None
    cue = cue_view(cue, home, ppf)
    portable = home / ("play-" + uuid.uuid4().hex)
    portable.mkdir()
    command = [
        str(runtime / "pcsx-redux.exe"),
        "-portable",
        str(portable),
        "-noupdate",
        "-bios",
        str(runtime / "openbios.bin"),
        "-iso",
        str(cue),
        "-run",
    ]
    try:
        session.play_process = _spawn(command, portable)
    except OSError:
        raise ValueError("play_failed") from None
    return {
        "requested": True,
        "mode": "patched" if saved else "original",
        "patch": saved[3] if saved else False,
        "verified_boot": False,
    }
