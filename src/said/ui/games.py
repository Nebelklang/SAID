"""Read-only game maps for the local interface: scans run in memory and never write to a game folder."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

from said.core.packs import PackStore
from said.game import adapters, cast, lines, plan, profile_draft, survey
from said.game import library as library_scan
from said.game import outline as outline_match
from said.game.mod import MEDIA, matches_audio_container

MAX_OUTLINE = 256 * 1024  # characters of the outline JSON
OUTLINE_FILE = "outline.json"  # kept per game in the work folder (never in a game folder)
SCAN_FAILED = "scan_failed"
OVERVIEW_SECONDS = 60  # time budget of one game in the background overview
OVERVIEW_ABANDONED = 2  # the run ends when this many timed-out scans are still running
REFRESH_SECONDS = 5  # the library folders are listed again at most this often
MAX_LIBRARY_GAMES = 200
KINDS_SCHEMA = "said.ui.library_kinds.v1"
ID_PATTERN = re.compile(r"[0-9a-f]{20}")
MAX_AUDIO = 32 * 1024 * 1024


class GameUnavailable(Exception):
    """The requested document is not ready; `code` is the API error name."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def game_id_for(path):
    """The stable id of a game: a digest of its resolved install folder."""
    return hashlib.sha256(("game:" + os.path.normcase(str(path))).encode("utf-8")).hexdigest()[:20]


class _Game:
    def __init__(self, root, name=None):
        self.root = root
        self.name = name or root.name or "game"
        self.entry = None  # the folder name inside a library folder, for games that came from one
        self.available = True  # the install folder can be reached right now
        self.warning = None  # "missing" or "empty": work was started here, but the install is gone or nearly empty
        self.placeholder = False  # listed from the work folder only: the install is not in the library listing
        self.busy = 0  # background scans of this game that are running
        self.classified = None  # (kind, reason) found by the last scan or overview row
        self.overview = None  # small row from the background overview; never the lines document
        self.identification = None
        self.lock = threading.Lock()
        self.wwise_reviews = {}
        self.draft_lock = threading.Lock()
        self.outline_lock = threading.Lock()
        self.state = "idle"
        self.scan = 0
        self.result = None
        self.error = None
        self.draft = None
        self.cast = None
        self.outline = None  # the user's story outline (memory only); survives a rescan
        self.outline_match = None  # (scan, full match result) of the outline against that scan
        self.outline_loaded = False  # the kept outline file of the work folder was looked at (or replaced)


class GameCatalog:
    def __init__(self, roots, voice_models=(), language=None, work_dir=None, *, read_only=False):
        self.games = {}
        self.voice_models = [Path(path) for path in voice_models]
        self.language = language  # dubbing target: models trained in it lead the proposal
        for root in roots:
            path = Path(root)
            if not path.is_dir():
                raise ValueError("A game root must be an existing directory")
            label = path.name  # a linked game keeps the name of the link, not of its target
            path = path.resolve()
            game_id = game_id_for(path)
            if game_id in self.games:
                raise ValueError("Duplicate game root")
            self.games[game_id] = _Game(path, label)
        self._games_lock = threading.RLock()  # guards adding and dropping games; each game keeps its own lock
        self._refresh_lock = threading.Lock()
        self._refreshed = None
        self.library_roots = []
        self.kinds = {}  # folder name (case-folded) -> "application" or "game": the user's choice
        self._overview_lock = threading.Lock()
        self._overview_thread = None
        self._overview_stop = threading.Event()
        self.library = False  # set by the server entry point when the games come from a library folder
        self.read_only = read_only
        self.work = None
        if work_dir is not None:
            from .work import WorkFolder  # imported late: the work module needs this one
            self.work = WorkFolder(work_dir)
            if any(self.work.root == game.root or self.work.root.is_relative_to(game.root) for game in self.games.values()):
                raise ValueError("The work folder must be outside every game folder")
            self.kinds = self.work.load_kinds()

    def __bool__(self):
        return bool(self.games)

    def listing(self):
        return [{"id": game_id, "name": game.name} for game_id, game in list(self.games.items())]

    def kind_of(self, game):
        """`(kind, reason)`: the user's choice first, else what the last scan found, else game (not scanned yet)."""
        forced = self.kinds.get(game.name.casefold())
        if forced:
            return forced, "user_" + forced
        with game.lock:
            found = game.classified
        return found or ("game", "unscanned")

    def summary(self):
        """Name, scan state and known verdict of every game without starting a scan; no path leaves this method."""
        rows = []
        for game_id, game in list(self.games.items()):
            with game.lock:
                state, result, overview = game.state, game.result, game.overview
                available, warning = game.available, game.warning
                identity = game.identification if available else None
            known = self._known(state, result, overview)
            kind, reason = self.kind_of(game)
            rows.append({"id": game_id, "name": game.name, "state": state, "kind": kind, "kind_reason": reason,
                         "available": available, "state_warning": warning,
                         "lines": known["lines"] if known else None,
                         "verdict": known["verdict"] if known else None,
                         "voiced": known["voiced"] if known else None,
                         "unread": known["unread"] if known else [],
                         **({"identification": identity} if identity is not None else {})})
        return rows

    @staticmethod
    def _known(state, result, overview):
        """What is known about a game: the real scan result first, else the small overview row, else nothing."""
        if result is not None:
            document = result["lines"]
            return {"verdict": library_scan.verdict_for(document), "lines": document["totals"]["lines"],
                    "voiced": document["totals"]["voiced"],
                    "unread": [row["extension"] for row in document["unread"][:library_scan.UNREAD_ROWS]]}
        if state == "failed":
            return {"verdict": "failed", "lines": 0, "voiced": 0, "unread": []}
        return overview

    def overview_state(self):
        done = total = 0
        for game in list(self.games.values()):
            with game.lock:
                if game.available and not game.warning:
                    total += 1
                    done += game.overview is not None or game.result is not None
        thread = self._overview_thread
        return {"running": thread is not None and thread.is_alive(), "done": done, "total": total}

    def overview_start(self):
        """Begin one background pass over the games that nothing is known about; False if one is already active."""
        with self._overview_lock:
            if self._overview_thread is not None and self._overview_thread.is_alive():
                return False
            self._overview_stop.clear()
            self._overview_thread = threading.Thread(target=self._overview_run, daemon=True)
            self._overview_thread.start()
            return True

    def overview_stop(self):
        """Ask the running pass to end before its next game."""
        self._overview_stop.set()

    def _overview_run(self):
        abandoned = []
        signatures = self._signatures()
        for game in list(self.games.values()):
            if self._overview_stop.is_set():
                return
            with game.lock:
                skip = (game.overview is not None or game.result is not None or game.state not in ("idle", "failed")
                        or not game.available or game.warning is not None)
                if not skip:
                    game.busy += 1
            if skip:
                continue
            try:
                row, worker = library_scan.scan_one(game.root, seconds=OVERVIEW_SECONDS, auto_install=False,
                                                    signatures=signatures)
            except BaseException:
                with game.lock:
                    game.busy -= 1
                raise
            if worker is not None:
                abandoned.append(worker)
            small = {"verdict": row["verdict"], "lines": row["lines"], "voiced": row["voiced"],
                     "unread": [item["extension"] for item in row["unread"]], "seconds": row["seconds"],
                     "error": row.get("error")}
            with game.lock:
                game.overview = small
                game.identification = row.get("identification")
                game.classified = (row["kind"], row["kind_reason"])
                game.busy -= 1
            if sum(thread.is_alive() for thread in abandoned) >= OVERVIEW_ABANDONED:
                return

    def _game(self, game_id):
        return self.games[game_id]

    @staticmethod
    def _refuse(game):
        """Raise the error code of a game whose install cannot be scanned right now."""
        with game.lock:
            available, warning = game.available, game.warning
        if not available or warning == "missing":
            raise GameUnavailable("gameUnavailable")
        if warning == "empty":
            raise GameUnavailable("gameEmpty")

    def require_available(self, game_id):
        self._refuse(self._game(game_id))

    def project_options(self, game_id):
        self.require_available(game_id)
        signatures = PackStore().game_signatures()
        structure = library_scan._structure(self.games[game_id].root, signatures)
        identity = library_scan.identify(structure, signatures)
        choices = [{"work": row.get("display_name") or row["game_id"], "edition": "",
                    "evidence": row["profile_id"] + " · " + row["game_id"]}
                   for row in signatures if row["profile_id"] in identity["profile_ids"]]
        return {"state": identity["state"], "choices": choices}

    def autostart(self, game_id):
        """Start the first scan of an idle game that can be scanned; anything else is left as it is."""
        game = self._game(game_id)
        with game.lock:
            idle = game.state == "idle"
        if idle:
            try:
                self.start(game_id)
            except GameUnavailable:
                pass

    def start(self, game_id):
        """Begin one scan unless one is running; returns whether a thread was launched."""
        game = self._game(game_id)
        self._refuse(game)
        with game.lock:
            if game.state == "scanning":
                return False
            game.state, game.scan, game.result, game.error, game.draft, game.cast = \
                "scanning", game.scan + 1, None, None, None, None
            scan = game.scan
        threading.Thread(target=self._run, args=(game, scan), daemon=True).start()
        return True

    def rescan(self, game_id):
        return self.start(game_id)

    def _run(self, game, scan):
        structure = None
        identity = None
        try:
            signatures = self._signatures()
            if signatures:
                structure = library_scan._structure(game.root, signatures)
                identity = library_scan.identify(structure, signatures)
            census = survey.survey(game.root)
            document = lines.index(game.root, auto_install=False)
            skipped = adapters.assets(game.root, auto_install=False)["skipped_adapters"]
            voiced = {clip["asset"] for row in document["lines"] for clip in row["audio"]}
            result = {"survey": census, "lines": document, "audio_ids": voiced,
                      "skipped": [{"id": row["id"], "install": row["install"]} for row in skipped]}
            state, error = "ready", None
        except Exception:
            result, state, error = None, "failed", SCAN_FAILED
            missing = self._missing()
        else:
            missing = []
        classified = None
        if result is not None:
            document, census = result["lines"], result["survey"]
            totals = document["totals"]
            audio = sum(1 for row in document.get("_assets", {}).values() if row["kind"] == "audio")
            family = census["engine"]["family"]
            classified = library_scan.classify(
                game.root, engine=None if family == "unknown" else family, lines=totals["lines"],
                voiced=totals["voiced"], dialogue=totals["dialogue"], interface=totals["interface"], audio_files=audio,
                structure=structure)
        with game.lock:
            if game.scan == scan:
                game.state, game.result, game.error, game.missing = state, result, error, missing
                game.classified = classified or game.classified
                game.identification = identity

    @staticmethod
    def _signatures():
        try:
            return PackStore().game_signatures()
        except (OSError, ValueError, RuntimeError) as error:
            print("said: installed game signatures unavailable: " + type(error).__name__, file=sys.stderr)
            return ()

    @staticmethod
    def _missing():
        """Adapters whose library is absent: the usual reason a scan cannot read a container."""
        try:
            return [{"id": row["id"], "install": row["install"]} for row in adapters.listing()
                    if not row["available"] and row["install"]]
        except Exception as error:  # a broken third-party adapter must not hide the scan failure itself
            print("said: adapter listing failed: " + type(error).__name__, file=sys.stderr)
            return []

    def describe(self, game_id):
        game = self._game(game_id)
        with game.lock:
            state, result, error = game.state, game.result, game.error
            missing = list(getattr(game, "missing", []))
            available, warning = game.available, game.warning
            identity = game.identification if available else None
        kind, reason = self.kind_of(game)
        row = {"id": game_id, "name": game.name, "state": state, "complete": None, "engine": None, "totals": None,
               "available": available, "state_warning": warning, "kind": kind, "kind_reason": reason,
               "skipped_adapters": missing if state == "failed" else [], "error": error,
               **({"identification": identity} if identity is not None else {})}
        if result is not None:
            census, document = result["survey"], result["lines"]
            totals = document["totals"]
            if any(r["kind"] == "wwise_bank" for r in census.get("containers", ())):
                row["wwise"] = True
            if "iostore" in census:
                row["iostore"] = census["iostore"]
            row.update(
                complete=bool(census["complete"] and document["complete"] and not result["skipped"]),
                engine={key: census["engine"][key] for key in ("family", "version", "status")},
                totals={"files": census["totals"]["files"], "bytes": census["totals"]["bytes"],
                        "containers": census["containers_total"], "lines": totals["lines"],
                        "voiced": totals["voiced"], "unvoiced": totals["unvoiced"], "without_text": totals["without_text"],
                        "ambiguous": totals["ambiguous"], "dialogue": totals["dialogue"],
                        "interface": totals["interface"], "direction": totals["direction"], "scenes": len(document["scenes"]),
                        "speakers": len(document["speakers"])},
                skipped_adapters=list(result["skipped"]))
        return row

    def _ready_scan(self, game):
        with game.lock:
            state, scan, result = game.state, game.scan, game.result
        if state == "ready":
            return scan, result
        self._refuse(game)
        raise GameUnavailable("gameScanFailed" if state == "failed" else "gameScanning")

    def addon_source(self, game_id, offset=None):
        """One bounded page from an existing scan. Never resolve a path supplied by a tool."""
        game = self._game(game_id)
        scan, result = self._ready_scan(game)
        with game.lock:
            if game.scan != scan or not game.available:
                raise GameUnavailable("gameUnavailable")
            identity = game.identification or {}
        lines = result["lines"]["lines"]
        page = {"game": game_id, "scan": scan, "total": len(lines),
                "profile": identity.get("game_id") if identity.get("state") == "matched" else None}
        if offset is not None:
            if offset > len(lines):
                raise ValueError("Invalid offset")
            fields = ("id", "scene", "speaker", "section", "text", "category", "kind", "voiced", "ambiguous")
            page["rows"] = [{key: row.get(key) for key in fields} for row in lines[offset:offset + 512]]
        return page

    def lines_document(self, game_id):
        _, result = self._ready_scan(self._game(game_id))
        return result["lines"]

    def audio(self, game_id, asset_id):
        """Bytes and media type of one clip that the lines document lists; anything else is unknown."""
        game = self._game(game_id)
        _, result = self._ready_scan(game)
        if asset_id not in result["audio_ids"]:
            raise KeyError(asset_id)
        try:
            record = result["lines"].get("_assets", {}).get(asset_id)
            data, name = adapters.read_bytes(game.root, asset_id, max_bytes=MAX_AUDIO, auto_install=False, record=record)
            extension = os.path.splitext(name)[1].lower()
            if extension not in MEDIA or not matches_audio_container(extension, data):
                raise ValueError("Unreadable audio")
        except Exception:
            raise GameUnavailable("gameAudioUnavailable") from None
        return data, MEDIA[extension]

    def unity_editor(self, game_id, *, verify=False):
        from said.game.unity_bundle import EDITORS

        game = self._game(game_id)
        with game.lock:
            if game.state != "ready" or not game.available:
                return None
            census = game.result["survey"]
        engine = census["engine"]
        version = engine["version"]
        if (engine["family"] != "unity" or engine["status"] != "evidenced" or version not in EDITORS
                or not census["complete"] or census["containers_total"] != len(census["containers"])):
            return None
        if verify:
            bundles = [game.root / row["path"] for row in census["containers"] if row["kind"] == "unity_bundle"]
            if not bundles or any(not p.resolve(strict=True).is_relative_to(game.root)
                                  or survey._unity_version(p) != version for p in bundles):
                return None
        return version

    def overlay_source(self, game_id, document, *, unreal=False):
        """Resolve an original exclusively from the current game's audio inventory."""
        game = self._game(game_id)
        self._refuse(game)
        _, result = self._ready_scan(game)
        from said.game.zip_assets import _asset_id

        assets = result["lines"]["_assets"]
        containers = set()
        for item in document["items"]:
            deliver = item.get("deliver")
            if not isinstance(deliver, dict) or deliver.get("kind") != "replace_member":
                raise ValueError("Not a replacement")
            container, member = deliver.get("container"), deliver.get("member")
            if not (isinstance(container, str) and container and isinstance(member, str) and member):
                raise ValueError("Missing target")
            record = assets.get(_asset_id(container, member))
            if (not record or record["adapter"] != ("unrealpak" if unreal else "godot")
                    or record["container"] != container or record["member"] != member):
                raise ValueError("Original differs from inventory")
            if unreal:
                if record["unreal_base"] != item.get("unreal_base"):
                    raise ValueError("Unreal index differs from inventory")
            elif (record["base_sha256"] != item.get("godot_base")
                  or record["target_sha256"] != item.get("target_sha256")):
                raise ValueError("Godot asset differs from inventory")
            containers.add(record["container"])
        if len(containers) != 1:
            raise ValueError("Expected one overlay container")
        path = game.root / containers.pop()
        if not path.resolve(strict=True).is_relative_to(game.root):
            raise ValueError("Overlay source outside game")
        return path

    def draft(self, game_id):
        game = self._game(game_id)
        scan, _ = self._ready_scan(game)
        with game.draft_lock:
            with game.lock:
                cached = game.draft if game.scan == scan else None
            if cached is not None:
                return cached
            self._refuse(game)
            try:
                document = profile_draft.draft(game.root, auto_install=False)
            except Exception:
                raise GameUnavailable("gameScanFailed") from None
            with game.lock:
                if game.scan == scan:
                    game.draft = document
            return document

    def cast(self, game_id):
        """Name-only model proposal for the scanned speakers; the model folders are listed once per scan."""
        game = self._game(game_id)
        scan, result = self._ready_scan(game)
        if not self.voice_models:
            return {"configured": False}
        proposal, _ = self._cast_for_scan(game, scan, result["lines"])
        return proposal

    def _cast_for_scan(self, game, scan, document):
        with game.draft_lock:
            with game.lock:
                cached = game.cast if game.scan == scan else None
            if cached is not None:
                return cached
            try:
                models = cast.scan_models(self.voice_models)
                proposal = {"configured": True, **cast.propose(document["speakers"], models, language=self.language)}
            except (OSError, ValueError):
                raise GameUnavailable("gameCastUnavailable") from None
            with game.lock:
                if game.scan == scan:
                    game.cast = proposal, models
            return proposal, models

    def remember(self, game_id):
        """Keep the game's name and library entry next to its work data, so the game can be listed if its install goes."""
        game = self.games.get(game_id)
        if self.work is not None and game is not None:
            self.work.remember(game_id, {"name": game.name, "library_entry": game.entry})

    def set_kind(self, game_id, kind):
        """Keep the user's choice `application` or `game` (None clears it) for this game's folder name."""
        if kind not in ("application", "game", None):
            raise ValueError("Kind must be application or game")
        game = self._game(game_id)
        key = game.name.casefold()
        if kind is None:
            self.kinds.pop(key, None)
        else:
            self.kinds[key] = kind
        if self.work is not None:
            self.work.save_kinds(dict(self.kinds))
        return next(row for row in self.summary() if row["id"] == game_id)

    def attach_library(self, roots):
        """Remember the library folders this catalog was listed from and mark the games that came from them."""
        self.library_roots = [Path(root) for root in roots]
        self.library = True
        self.refresh_library(force=True)

    def _started(self, game_id):
        try:
            return self.work is not None and (self.work.root / game_id).is_dir()
        except OSError:
            return False

    @staticmethod
    def _probe(root, started):
        """`missing` (folder or drive gone), `empty` (started games only: nearly no files) or None."""
        try:
            if not root.is_dir():
                return "missing"
            return "empty" if started and not library_scan._has_files(root) else None
        except OSError:
            return "missing"

    def refresh_library(self, *, force=False):
        """List the library folders again (no scan) at most every few seconds; see `_relist`. True if it ran."""
        if not self.library_roots:
            return False
        with self._refresh_lock:
            now = time.monotonic()
            if not force and self._refreshed is not None and now - self._refreshed < REFRESH_SECONDS:
                return False
            self._refreshed = now
            self._relist()
        return True

    def _relist(self):
        listed = {}
        for base in self.library_roots:
            try:
                chosen = library_scan.candidates(base, limit=MAX_LIBRARY_GAMES, follow_links=True)[0]
            except (OSError, ValueError):  # an unplugged drive: its games turn unavailable below
                continue
            for path in chosen:
                try:
                    resolved = path.resolve()
                except OSError:
                    continue
                listed.setdefault(game_id_for(resolved), (resolved, path.name))
        with self._games_lock:
            for game_id, (root, entry) in listed.items():
                game = self.games.get(game_id)
                if game is None:
                    game = self.games[game_id] = _Game(root, entry)
                game.entry = game.entry or entry
                game.placeholder = False  # the install is in the listing again
            for game_id, record in self._remembered().items():
                if game_id in self.games or not record.get("library_entry"):
                    continue
                for base in self.library_roots:
                    root = base / record["library_entry"]
                    if game_id_for(root) in self.games:
                        break
                    game = _Game(root, record["name"])
                    game.entry, game.placeholder = record["library_entry"], True
                    self.games[game_id] = game
                    break
            for game_id, game in list(self.games.items()):
                started = self._started(game_id)
                state = self._probe(game.root, started)
                with game.lock:
                    game.available = state != "missing"
                    game.warning = state if started else None
                    droppable = (game.entry is not None and not started and state == "missing"
                                 and game.result is None and game.overview is None and game.busy == 0
                                 and game.state != "scanning")
                    healthy_placeholder = game.placeholder and state is None
                if droppable or healthy_placeholder:
                    del self.games[game_id]

    def _remembered(self):
        if self.work is None:
            return {}
        try:
            return self.work.remembered()
        except OSError:
            return {}

    def _story(self, game_id, game, scan, document):
        """Match the outline against the request's scan and cache it while that scan is current."""
        with game.lock:
            stored, cached, loaded = game.outline, game.outline_match, game.outline_loaded
        if stored is None and not loaded:
            stored = self._restore_outline(game_id, game, document)
            cached = None
        if stored is None:
            return None
        if cached is not None and cached[0] == scan:
            return cached[1]
        matched = outline_match.match(document, stored)
        with game.lock:
            if game.scan == scan and game.outline is stored:
                game.outline_match = (scan, matched)
        return matched

    def _outline_file(self, game_id):
        """The kept outline of this game inside the work folder (never inside a game folder), or None."""
        if self.work is None:
            return None
        return self.work.root / game_id / OUTLINE_FILE

    def _restore_outline(self, game_id, game, document):
        """Load the outline kept in the work folder once; a missing, oversized or broken file is ignored."""
        with game.outline_lock:
            with game.lock:
                if game.outline_loaded:
                    return game.outline
            stored = None
            path = self._outline_file(game_id)
            try:
                if path is not None and path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_OUTLINE * 4:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if len(json.dumps(data, ensure_ascii=False, allow_nan=False)) <= MAX_OUTLINE:
                        outline_match.match(document, data)
                        stored = data
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                stored = None
            with game.lock:
                game.outline_loaded = True
                game.outline = stored
                return stored

    def _keep_outline(self, game_id, data):
        path = self._outline_file(game_id)
        if path is None:
            return
        temporary = path.with_name(".tmp-" + OUTLINE_FILE)
        try:
            self.remember(game_id)
            path.parent.mkdir(exist_ok=True)
            temporary.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            os.replace(temporary, path)
        except OSError:  # the outline stays in memory; keeping it is best effort
            try:
                temporary.unlink()
            except OSError:
                pass

    def set_outline(self, game_id, data):
        """Validate and keep an outline for this game in memory; returns the summarised match."""
        game = self._game(game_id)
        scan, result = self._ready_scan(game)
        if len(json.dumps(data, ensure_ascii=False, allow_nan=False)) > MAX_OUTLINE:
            raise ValueError("Outline is larger than %d bytes" % MAX_OUTLINE)
        matched = outline_match.match(result["lines"], data)
        stored = json.loads(json.dumps(data))
        with game.outline_lock:
            with game.lock:
                if game.scan != scan:
                    raise GameUnavailable("gameScanning")
                game.outline, game.outline_match, game.outline_loaded = stored, (scan, matched), True
            self._keep_outline(game_id, stored)
        return outline_match.summarise(matched)

    def clear_outline(self, game_id):
        game = self._game(game_id)
        with game.outline_lock:
            with game.lock:
                game.outline, game.outline_match, game.outline_loaded = None, None, True
            path = self._outline_file(game_id)
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass

    def outline_input(self, game_id):
        """Return the outline itself for an explicit local backup, without the scan."""
        game = self._game(game_id)
        scan, result = self._ready_scan(game)
        self._story(game_id, game, scan, result["lines"])
        with game.lock:
            if game.scan != scan or game.outline is None:
                raise KeyError(game_id)
            return game.outline

    def outline_state(self, game_id):
        game = self._game(game_id)
        scan, result = self._ready_scan(game)
        matched = self._story(game_id, game, scan, result["lines"])
        return None if matched is None else outline_match.summarise(matched)

    def plan_snapshot(self, game_id, target, mode):
        """Game root, lines and the plan derived from the same completed scan."""
        game = self._game(game_id)
        scan, result = self._ready_scan(game)
        document = result["lines"]
        proposal = None
        if self.voice_models:
            proposal, models = self._cast_for_scan(game, scan, document)
            if target != self.language:  # voices trained in the plan's own target lead
                proposal = cast.propose(document["speakers"], models, language=target)
        story = self._story(game_id, game, scan, document)
        return game.root, document, plan.build(document, target=target, mode=mode, cast=proposal, story=story)

    def full_plan(self, game_id, target, mode):
        return self.plan_snapshot(game_id, target, mode)[2]

    def plan(self, game_id, target, mode):
        result = self.full_plan(game_id, target, mode)
        del result["items"]
        return result
