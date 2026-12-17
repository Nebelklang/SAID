"""Confirm an operator-bound job or import a new local text project from the browser."""
from contextlib import ExitStack
from pathlib import Path
import json
import os
import sqlite3
from fractions import Fraction
import re
import uuid
from threading import Lock

from said.core.jobs import _while_shared, atomic_new, exclusive_rename_supported, rename_exclusive, write_receipt
from said.core.packs import PackStore
from said.core.project import canonical_locale
from said.core.provenance import hash_file, hash_json
from said.core.model_setup import _local_path, configured_faster_whisper_directory, configured_parakeet
from said.review.files import _identity
from said.text import job
from said.text.job import INIT_RECEIPT, INIT_SCHEMA, TextJobError, create_job
from said.text.migration import PATHS

from . import bible_workspace
from .workspaces import Workspace, document, local_path, plain


class ProjectCreation:
    def __init__(self, arguments, workspaces, state_root):
        target, source, fmt, source_locale, target_locale = arguments
        self.target = plain(Path(target)).resolve()
        self.source = plain(Path(source)).resolve(strict=True)
        if not self.target.parent.is_dir() or self.target == self.target.parent:
            raise ValueError("Choose a project directory inside an existing parent")
        if not self.source.is_file() or self.source.is_relative_to(self.target):
            raise ValueError("Choose a source file outside the project directory")
        if self.target.is_relative_to(state_root) or state_root.is_relative_to(self.target):
            raise ValueError("The project directory cannot overlap application state")
        for workspace in workspaces.values():
            if self.target == workspace.root and workspace.kind == "project" and not workspace.read_only:
                continue
            if self.target.is_relative_to(workspace.root) or workspace.root.is_relative_to(self.target):
                raise ValueError("The project directory overlaps a registered workspace")
        if fmt not in ("json", "locres"):
            raise ValueError("Supported formats: locres, json")
        self.fmt = fmt
        self.source_locale = canonical_locale(source_locale)
        self.target_locale = canonical_locale(target_locale)
        self.sha256 = hash_file(self.source)
        self.lock = Lock()
        result = self._run(existing_only=True)
        self.state = result["status"] if result else "ready"
        self.workspace = Workspace(self.target) if result else None

    def _run(self, *, existing_only=False):
        source = plain(self.source)
        if source.resolve() != self.source or not source.is_file():
            raise TextJobError("Selected source is no longer available", "stale")
        return create_job(plain(self.target), source, self.fmt, self.source_locale, self.target_locale,
                          expected_source_sha256=self.sha256, existing_only=existing_only)

    def describe(self):
        return {"source_name": self.source.name, "target_name": self.target.name, "format": self.fmt,
                "source_locale": self.source_locale, "target_locale": self.target_locale,
                "source_sha256": self.sha256, "state": self.state,
                "workspace": self.workspace.id if self.workspace else None}

    def recover(self):
        """Recognize a finished initialization while the caller holds the session lock."""
        if self.workspace is not None:
            return self.workspace
        try:
            config = document(self.target, PATHS["config"])
            if not isinstance(config, dict):
                return None
            intent = document(self.target, INIT_RECEIPT)
            if not isinstance(intent, dict) or intent.get("schema") != INIT_SCHEMA:
                return None
            created = intent.get("created_at")
            fingerprint = intent.get("fingerprint")
            if (not isinstance(created, str) or not created
                    or not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", fingerprint)
                    or not (config.get("created_at") == created == config.get("written_at"))):
                return None
            if self._run(existing_only=True) is None:
                return None
            workspace = Workspace(self.target)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return None
        self.workspace = workspace
        self.state = "existing"
        return workspace

    def confirm(self):
        result = self._run()
        self.workspace = self.workspace or Workspace(self.target)
        if self.state == "ready":
            self.state = result["status"]
        return self.workspace


class ProjectInputError(ValueError):
    """Public, bounded validation code for the local setup form."""


class AudioImportError(ProjectInputError):
    """Only localized error keys may be returned to the browser."""


def _archive_import_wav(path, created, archive):
    """Keep only this attempt's WAV outside the project catalogue, without replacing anything."""
    def move():
        for suffix in ("", "." + uuid.uuid4().hex):
            plain(archive)
            try:
                current = path.lstat()
            except FileNotFoundError:
                return
            if not os.path.samestat(created, current):
                return
            try:
                rename_exclusive(path, archive / (path.parent.name + suffix + ".wav"))
                return
            except FileExistsError:
                if suffix:
                    raise

    _while_shared(move, 1.0)


_PROJECT_DIR = re.compile(r"(?:[\w -]{1,48}--)?([a-f0-9]{32})")


def _project_dir(selection):
    # The suffix stays stable even when two editions share a title. Do not
    # use a path, language or a translated Bible title as project identity.
    title = selection["work"]
    suffix = ""
    if selection["medium"] == "episode":
        suffix = " S" + selection["season"][:4] + "E" + selection["episode"][:4]
    label = re.sub(r"[^\w-]+", " ", title[:36] + suffix).strip(" -_") or "SAID"
    return label + "--" + uuid.uuid4().hex


class BrowserProjects:
    """Only import user-provided text into new, application-owned directories."""

    def __init__(self, state_root, workspaces, games, read_only=False):
        self.root = local_path(state_root, "projects")
        self.workspaces = workspaces
        self.games = games
        self.packs = PackStore()
        self.media = None
        self._book = None
        self.disc = None
        from .project_external import ExternalImports
        self.external = ExternalImports()
        self.originals = {}
        self.dubforge = {}
        self.note_pins = {}
        self.inline_parts = {}
        self.unchanged_targets = {}
        self.incomplete_notes = set()
        self.import_formats = {}
        self.imports = {}
        self.read_only = read_only
        self.lock = Lock()
        from .project_locations import Locations
        self.locations = Locations(self.root)
        self._discover()

    def _discover(self):
        for folder in self.locations.folders():
                try:
                    if not folder.is_dir() or not self.locations.identity(folder):
                        continue
                    record = document(folder, "start.json")
                    if record and record.get("schema") == "said.ui.start.v1":
                        token = record.get("import_id")
                        signature = record.get("import_sha256")
                        recover = False
                        if isinstance(token, str) and re.fullmatch("[0-9a-f]{32}", token):
                            # Reserve before reading jobs. Incomplete or ambiguous groups
                            # cannot safely be recreated from an unanswered request.
                            recover = (
                                token not in self.imports and isinstance(signature, str)
                                and re.fullmatch("[0-9a-f]{64}", signature)
                            )
                            self.imports[token] = (None, None)
                        targets = record.get("targets", [None])
                        if not isinstance(targets, list) or not 1 <= len(targets) <= 32 or len(set(targets)) != len(targets):
                            continue
                        group = {}
                        source_locale = None
                        for index in range(len(targets)):
                            workspace = self._workspace(folder, record, index)
                            metadata = workspace.metadata()
                            if token is not None:
                                language = metadata.get("source_locale")
                                if not language or (index and language != source_locale):
                                    raise ValueError("Inconsistent imported source language")
                                source_locale = language
                            group[workspace.id] = workspace
                        if not self.read_only:
                            self.locations.register(folder,group)
                        if recover:
                            self.imports[token] = (signature, next(iter(group)))
                        for key, workspace in group.items():
                            self.workspaces.setdefault(key, workspace)
                except (ValueError, OSError, AttributeError, KeyError, TypeError):
                    continue

    @property
    def library_roots(self):
        return tuple(self.locations.roots.values())

    def _media_revision(self, candidate=None):
        path = Path(_local_path(str(self.media_path if candidate is None else candidate)))
        if not path.is_file():
            raise ValueError("Expected a regular media file")
        return hash_json([str(path), _identity(path.stat())])

    def bind_media(self, path, expected=None):
        from said.dialogue.readers import media_tracks, PROJECT_VIDEO

        if path.suffix.lower() not in (*PROJECT_VIDEO, ".m4b", ".m4a", ".mp3", ".wav", ".flac", ".ogg", ".opus"):
            raise ValueError("Unsupported media file")
        candidate = path.absolute()
        revision = self._media_revision(candidate)
        try:
            tracks, chapters = media_tracks(candidate, with_chapters=True)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError("Cannot inventory local media. Check the file and ffprobe.") from exc
        if revision != self._media_revision(candidate) or (expected and revision!=expected):
            raise ValueError("Media changed during inventory")
        self._book = None
        self.media_path = candidate
        self.media = {"name": path.name, "revision": revision, "tracks": tracks, "chapters": chapters}

    def choose_media(self, data):
        from .disc_session import choose

        if set(data)=={"action","workspace"} and data["action"]=="relink":
            if not isinstance(data["workspace"],str):
                raise ProjectInputError("mediaInvalid")
            ws = self.workspaces.get(data["workspace"])
            if not ws or ws.read_only or not ws.media:
                raise ProjectInputError("mediaInvalid")
            pin = ws.media.get("container_sha256") or ws.media.get("clock",{}).get("container_sha256")
            if not pin:
                raise ProjectInputError("mediaInvalid")
            with self.lock:
                before = self.media and self.media["revision"]
            chosen = choose("media")
            if not chosen:
                return {"cancelled":True}
            path = plain(Path(chosen))
            revision = self._media_revision(path)
            if hash_file(path)!=pin:
                raise ProjectInputError("mediaChanged")
            with self.lock:
                self._check_revision(before)
                if self._media_revision(path)!=revision:
                    raise ProjectInputError("mediaChanged")
                self.bind_media(path,expected=revision)
                return {"media":self.media}
        if set(data) != {"action", "revision"} or data["action"] not in ("pick","clear"):
            raise ProjectInputError("mediaInvalid")
        with self.lock:
            self._check_revision(data["revision"])
        # Keep the session usable while a native dialog is waiting.
        chosen = choose("media") if data["action"] == "pick" else None
        with self.lock:
            self._check_revision(data["revision"])
            if chosen is None:
                self._book = self.media = self.media_path = None
            elif not chosen:
                return {"cancelled":True}
            else:
                self.bind_media(Path(chosen))
            return {"media":self.media}

    def _check_revision(self, revision):
        if revision != (self.media["revision"] if self.media else None):
            raise ProjectInputError("mediaChanged")

    def _video_script(self, choice, source, folder, rollback, plan, medium):
        """Use explicit speech intervals without inferring silence from a soundtrack."""
        backing = {k:v for k,v in choice.items() if k != "script"}
        if (medium not in ("film","episode","game") or not plan or "voice" not in plan["goals"]
                or set(backing) not in ({"index","revision"},{"index","revision","dialogue"},{"index","revision","dialogue","mixed"}) or type(choice["index"]) is not int
                or not self.media or choice["revision"]!=self.media["revision"]
                or self._media_revision()!=choice["revision"]):
            raise ProjectInputError("mediaChanged")
        tracks = self.media["tracks"]
        video = next((t for t in tracks if t["type"]=="video"),None)
        track = next((t for t in tracks if t["index"]==choice["index"]),None)
        script = choice["script"]
        if (not video or not track or track["type"] not in ("video","subtitle","audio")
                or (track["type"]=="audio") != ("dialogue" in backing)
                or ("mixed" in backing and "dialogue" not in backing)
                or not isinstance(script,list) or not 1<=len(script)<=1000):
            raise ProjectInputError("scriptInvalid")
        limit = (track if track["type"]=="video" else video).get("duration_ms",359999999)
        rows = []
        for i, row in enumerate(script,1):
            if (not isinstance(row,dict) or set(row)!={"start_ms","end_ms","speaker","text"}
                    or any(type(row[k]) is not int for k in ("start_ms","end_ms"))
                    or not 0<=row["start_ms"]<row["end_ms"]<=limit
                    or not isinstance(row["text"],str) or not row["text"].strip()
                    or len(row["text"])>400 or "-->" in row["text"] or not row["text"].isprintable()
                    or not isinstance(row["speaker"],str) or len(row["speaker"])>80 or not row["speaker"].isprintable()):
                raise ProjectInputError("scriptInvalid")
            rows.append({**row,"text":row["text"].strip(),"speaker":row["speaker"].strip() or None,
                         "id":f"voice/{track['index']}/{i}","settings":{},"source_cue_id":None})
        metadata = {"name":self.media["name"],"revision":choice["revision"],"track":track,
                    "timing":"manual"}
        if track["type"]!="video":
            raw, metadata = self._track_source(backing,source,folder,rollback,captions=track["type"]=="audio")
            if raw is None:
                return None, metadata
            rows = json.loads(raw) + rows
            metadata.setdefault("timing","embedded")
        rows.sort(key=lambda r:r["start_ms"])
        return json.dumps(rows,ensure_ascii=False).encode(), {
            **metadata,"review_required":True}

    def _track_source(self, choice, source, folder, rollback, *, audiobook=False, captions=False):
        from said.dialogue.readers import embedded_cues

        audio = isinstance(choice, dict) and "dialogue" in choice
        fields = {"revision", "index", "dialogue"} if audio else {"revision", "index"}
        mixed = audio and captions and choice.get("mixed") is True
        if mixed:
            fields.add("mixed")
        if (not self.media or not isinstance(choice, dict) or set(choice) != fields
                or type(choice["index"]) is not int or choice["revision"] != self.media["revision"]
                or self._media_revision() != choice["revision"]):
            raise ProjectInputError("mediaChanged")
        track = next((t for t in self.media["tracks"] if t["index"] == choice["index"]), None)
        if audio:
            if not track or track["type"] != "audio" or choice["dialogue"] is not True:
                raise AudioImportError("audioHint")
            if audiobook or captions:
                return self._book_source(track, source, captions=captions, mixed=mixed)
            return self._audio_source(track, source, folder, rollback)
        if not track or not track["format"]:
            raise ProjectInputError("mediaInvalid")
        try:
            rows = embedded_cues(self.media_path, track["index"], track["format"],
                                 mov_text=track["codec"] == "mov_text", keep_timestamps=True)
        except FileNotFoundError as exc:
            raise ProjectInputError("decoderMissing") from exc
        except (OSError, ValueError) as exc:
            raise ProjectInputError("mediaInvalid") from exc
        if self._media_revision() != choice["revision"]:
            raise ProjectInputError("mediaChanged")
        for i, row in enumerate(rows, 1):
            row["id"] = f"sub/{track['index']}/{i}"
        raw = json.dumps(rows, ensure_ascii=False).encode("utf-8")
        return raw, {"name": self.media["name"], "revision": choice["revision"], "track": track}

    def _book_source(self, track, locale, *, captions=False, mixed=False):
        from .audiobook import Book, OfflineWhisper, RATE
        from ..dialogue import spoken_reference as spoken
        from ..dialogue.cascade import Cascade

        model, primary = configured_faster_whisper_directory(), configured_parakeet()
        if not (model or primary):
            raise AudioImportError("audioModel")
        revision = self.media["revision"]
        separator = model_id = None
        if mixed:
            studio = getattr(self, "sound_studio", None)
            if not studio:
                raise AudioImportError("dialogueModel")
            pref = studio.preferences({"prepare":True})
            if pref["state"] != "ready":
                raise AudioImportError("dialogueModel")
            from ..game import tiger_worker, mdx_worker
            selected = pref["model"]
            model_id = [selected, *([tiger_worker.RUNTIME,tiger_worker.PINS[selected][2]]
                        if selected=="tiger-dnr" else [mdx_worker.RUNTIME,mdx_worker.WEIGHT_SHA])]
            def separator(samples, rate):
                return studio.scene_dialogue(samples, rate, selected)[0]
        binding = (revision, track["index"], locale, model, primary, captions, model_id)
        def validate():
            if self._media_revision() != revision:
                raise AudioImportError("mediaChanged")
        try:
            if not self._book or self._book[0] != binding:
                self._book = None
                try:
                    engine = spoken.Recognizer(Path(model), segments=True) if model else None
                    if primary:
                        engine = Cascade(primary, engine, True)
                except ModuleNotFoundError as exc:
                    if not model or not exc.name.startswith("game_dubbing_pipeline"):
                        raise
                    engine = OfflineWhisper(model)
                self._book = (binding, Book(self.root.parent, self.media_path, track["index"], locale, engine, captions=captions,
                                            separator=separator, model_id=model_id))
            book = self._book[1]
            book.advance(validate)
        except AudioImportError:
            self._book = None
            raise
        except ImportError as exc:
            self._book = None
            raise AudioImportError("audioModel") from exc
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            self._book = None
            raise AudioImportError("bookRead") from exc
        if not book.done:
            return None, {"audiobook":{"sections":book.count, "seconds":book.position // RATE}}
        self._book = None
        if not book.rows:
            raise AudioImportError("audioEmpty")
        offset = 0
        if captions:
            from said.dialogue import readers
            try:
                offset = readers.audio_origin(self.media_path, track, RATE, book.position)
                validate()
            except (OSError, KeyError, ValueError, IndexError, TypeError, ZeroDivisionError) as exc:
                raise AudioImportError("mediaInvalid") from exc
            for row in book.rows:
                for edge in ("start", "end"):
                    row[edge+"_ms"] = round(Fraction((row[edge+"_sample"]+offset)*1000, RATE))
                if row["start_ms"] < 0 or row["end_ms"] <= row["start_ms"]:
                    raise AudioImportError("mediaInvalid")
        checks = {}
        if captions:
            from collections import Counter
            flags = [[r["id"], r["start_ms"], r["comparison"]] for r in book.rows
                     if r["comparison"] != "agree"]
            checks = {"window_checks":dict(Counter(row.pop("comparison") for row in book.rows)),
                      "flagged_windows":flags[:100],
                      "missed_count":len(book.missed),
                      "missed_ms":[[round((x+offset)*1000/RATE) for x in pair] for pair in book.missed[:100]],
                      "dialogue_model":model_id[0] if model_id else None}
        return json.dumps(book.rows, ensure_ascii=False).encode(), {
            **checks,
            "name": self.media["name"], "revision":revision, "track":track,
            ("transcription" if captions else "audiobook"):{"sections":book.count, "binding":book.key},
            "clock":{"sample_rate":RATE,"samples":book.position,"index":track["index"],
                     "first_pts":offset,"time_base":f"1/{RATE}","format":"pcm_s16le",
                     "container_sha256":book.source},
            "review_required":True, "timing":"asr_estimated"}

    def _audio_source(self, track, locale, folder, rollback):
        from said.dialogue import readers, service, spoken_reference as spoken
        from said.core.jobs import project_lock

        model = configured_faster_whisper_directory()
        primary = configured_parakeet()
        if not model and not primary:
            raise AudioImportError("audioModel")
        try:
            from said.dialogue.cascade import Cascade
            recognize = spoken.Recognizer(Path(model), segments=True) if model else None
            if primary:
                recognize = Cascade(primary, recognize, True)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            raise AudioImportError("audioModel") from exc
        folder.mkdir(parents=True, exist_ok=False)
        pcm = folder / "dialogue.wav"
        try:
            with project_lock(folder, "dialogue-asr", write_status=False):
                if not exclusive_rename_supported():
                    raise AudioImportError("audioInvalid")
                archive = local_path(self.root.parent, ".private-rejected")
                archive.mkdir(mode=0o700, exist_ok=True)
                plain(archive)
                with pcm.open("xb") as output:
                    rollback.callback(_archive_import_wav, pcm, os.fstat(output.fileno()), archive)
                    clock = readers.dialogue_pcm(self.media_path, track, output, recognize.ffmpeg)
                clock["container_sha256"] = hash_file(self.media_path)
                if self._media_revision() != self.media["revision"]:
                    raise AudioImportError("mediaChanged")
                digest = hash_file(pcm)
                window = spoken.pcm_window(pcm, digest, recognize.hashes)
                reference = {"sha256": digest, "id": str(track["index"])}
                request = service.AsrJob(clock["container_sha256"], reference["id"], locale,
                                         reference, pcm.name, (), ())
                cue = hash_json(["media-dialogue-v1", clock, window.key, locale, recognize.identity])
                with service.Cache(service.default_cache_path()) as cache:
                    cache.create_spoken_reference_tables()
                    result, _ = spoken.observe(cache, recognize, request, window, cue, container=clock)
        except AudioImportError:
            raise
        except ImportError as exc:
            raise AudioImportError("audioModel") from exc
        except (OSError, ValueError, RuntimeError, sqlite3.Error, KeyError, TypeError) as exc:
            raise AudioImportError("audioInvalid") from exc
        if self._media_revision() != self.media["revision"]:
            raise AudioImportError("mediaChanged")
        origin = clock["first_pts"] * Fraction(clock["time_base"])
        rows = []
        for i, segment in enumerate(result["segments"], 1):
            row = {"id": f"asr/{track['index']}/{i}", **segment}
            for edge in ("start", "end"):
                absolute = origin + Fraction(segment[edge + "_sample"], window.sample_rate)
                row[edge + "_ms"] = round(absolute * 1000)
            rows.append(row)
        if not rows:
            raise AudioImportError("audioEmpty")
        return json.dumps(rows, ensure_ascii=False).encode("utf-8"), {
            "name": self.media["name"], "revision": self.media["revision"], "track": track,
            "spoken_reference": cue, "clock": clock, "timing": "asr_estimated",
            **{k: result[k] for k in ("engine", "reason", "review_required") if k in result}}

    @staticmethod
    def _job_root(folder, index, record):
        if record.get("layout") == "locale-v1":
            language = record["targets"][index] if "targets" in record else record["target"]
            if not isinstance(language, str) or canonical_locale(language) != language:
                raise ValueError("Invalid project language")
            return local_path(folder, "job-" + language)
        return local_path(folder, f"job-{index + 1}" if index else "job")

    @classmethod
    def _checked_job(cls, folder, record, index):
        root = cls._job_root(folder, index, record)
        config = job.config(root)
        if (("targets" in record and config["target_locale"] != record["targets"][index])
                or (record.get("layout") == "locale-v1" and root.name != "job-" + config["target_locale"])):
            raise ValueError("Unexpected project language")
        return root, config

    def _workspace(self, folder, record, index=0):
        root, config = self._checked_job(folder, record, index)
        ws = Workspace(root, read_only=self.read_only, subtitle=record["selection"]["evidence"],
                         language_group=(self.locations.identity(folder) or folder.name)[-32:] if "targets" in record else None,
                         start=record["selection"], media=record.get("media"), disc=record.get("disc"))
        if local_path(folder,"start.json").is_file():
            ws.id = self.locations.workspace_id(folder,ws,self.read_only)
        native = record.get("external")
        if isinstance(native, dict) and isinstance(native.get("format"), str):
            self.import_formats[ws.id] = native["format"]
            if native["format"] == "collection":
                prefixes = tuple(f"part{p['part']:02d}/" for p in native["parts"] if "xliff_inline" in p)
            else:
                prefixes = ("",) if "xliff_inline" in native else ()
            if prefixes:
                self.inline_parts[ws.id] = prefixes
            if native["format"] in ("xlf", "xliff", "collection") and native.get("notes_sha256"):
                self.note_pins[ws.id] = native["notes_sha256"]
            if native.get("unchanged_targets") and native.get("reference_locale") == config["target_locale"]:
                from said.text.migration import read_state
                entries = read_state(root, "inventory")["entries"]
                positions = native["unchanged_targets"]
                if not isinstance(positions, list) or not all(
                        type(i) is int and 0 <= i < len(entries) and entries[i].get("reference") for i in positions):
                    raise ValueError("Invalid protected translation mapping")
                self.unchanged_targets[ws.id] = frozenset(entries[i]["id"] for i in positions)
            if native.get("notes_incomplete"):
                self.incomplete_notes.add(ws.id)
        if (isinstance(native, dict) and native.get("format") == "fcproj"
                and native.get("reference_locale") == config["target_locale"] and "map_sha256" in native):
            self.dubforge[ws.id] = native
        return ws

    def options(self, medium, game):
        if medium not in ("game", "film", "episode", "audiobook"):
            raise ValueError("Invalid medium")
        choices = []
        if game:
            if medium != "game" or not self.games or game not in self.games.games:
                raise ValueError("Unknown game")
            return self.games.project_options(game)
        if medium != "game":
            # A Bible proves a work/edition for its own job only. Never copy continuity.
            for ws in list(self.workspaces.values()):
                if ws.kind != "project":
                    continue
                try:
                    snapshot = bible_workspace.describe(ws)["snapshot"]
                    production = snapshot["production"] if snapshot else {}
                    if production.get("medium") in (medium, None) and production.get("work"):
                        row = {"work": production["work"], "edition": production["edition"],
                               "evidence": "Bible · " + ws.id}
                        if medium == "episode":
                            for key in ("season", "episode"):
                                value = str(production.get(key, ""))
                                if re.fullmatch("[0-9]{1,4}", value):
                                    row[key] = value
                        choices.append(row)
                except (KeyError, OSError, ValueError, TypeError, AttributeError):
                    continue
            store = self.packs
            for item in store.list()["packs"]:
                if item["kind"] != "dialogue":
                    continue
                with store.open_dialogue(item["id"]) as path:
                    data = json.loads(path.read_bytes())
                for cut in [data.get("reference_cut_id"), *[row["cut"] for row in data.get("cuts", [])]]:
                    choices.append({"work": data["work"], "edition": cut or "",
                                    "evidence": item["id"] + " · " + data["build"]})
        return {"choices": choices, "state": "catalog" if choices else "unknown"}

    def works(self, query):
        if not isinstance(query, str) or not query.strip() or len(query) > 160:
            raise ValueError("Invalid catalogue query")
        if not hasattr(self.packs, "find_works"):
            return {"release": None, "works": [], "total": 0}
        return self.packs.find_works(query, limit=20)

    def verify_work(self, ref, selection):
        if not isinstance(ref, dict) or set(ref) != {"release", "pack", "query"}:
            raise ValueError("Invalid catalogue reference")
        result = self.works(ref["query"])
        row = next((work for work in result["works"] if work["pack"] == ref["pack"]), None)
        if (not row or not result["release"] or result["release"] != ref["release"]
                or selection["work"] != row["title"] or selection["game"]
                or selection["medium"] != {"series": "episode"}.get(row["medium"], row["medium"])
                or (selection["edition"] and selection["edition"] not in row["editions"])):
            raise ValueError("Catalogue changed")
        return " · ".join([row["pack"], result["release"]])

    def create(self, data):
        # The HTTP caller holds self.lock. Keep only a fingerprint and the
        # committed workspace id, never a second copy of the user's content.
        signature = None
        request_id = data.get("import_id")
        if "import_id" in data:
            if not isinstance(request_id,str) or not re.fullmatch("[0-9a-f]{32}",request_id):
                raise ProjectInputError("importConflict")
            data = {k:v for k,v in data.items() if k != "import_id"}
            signature = hash_json(data)
            if request_id in self.imports:
                expected, key = self.imports[request_id]
                if signature != expected or key not in self.workspaces:
                    raise ProjectInputError("importConflict")
                return {"workspace":key}
        from ..core import diagnostics
        with diagnostics.job("project_import") as run, ExitStack() as rollback:
            run.step("import")
            result = self._create(data, rollback, request_id, signature)
            run.step("save")
        if request_id and "workspace" in result:
            self.imports[request_id] = (signature,result["workspace"])
        return result

    def _create(self, data, rollback, request_id=None, signature=None):
        data = dict(data)
        destination = data.pop("location", self.locations.default)
        if self.locations.failed or destination not in self.locations.roots:
            raise ValueError("Unavailable project library")
        library = self.locations.checked(destination)
        has_track = "track" in data
        has_external = "external" in data
        if has_track and "disc" in data:
            raise ValueError("Choose one game source")
        if has_external and ("text" in data or has_track or "disc" in data):
            raise ProjectInputError("externalChanged")
        from . import project_plan
        if set(data) - {"plan", "catalog", "disc", "additional_targets"} != {"selection", "source", "target", "track" if has_track else "external" if has_external else "text"}:
            raise ValueError("Invalid import")
        selection = data["selection"]
        if not isinstance(selection, dict) or set(selection) != {
                "medium", "game", "work", "edition", "season", "episode", "evidence"}:
            raise ValueError("Invalid selection")
        if not all(isinstance(v, str) and len(v) <= 512 and v.isprintable() and v == v.strip()
                   for v in selection.values()):
            raise ValueError("Invalid selection")
        medium, game = selection["medium"], selection["game"]
        binding = None
        if "disc" in data:
            if medium != "game" or not self.disc:
                raise ValueError("Invalid game source")
            binding = self.disc.action(data["disc"], project=True)
        work, edition = selection["work"], selection["edition"]
        season, episode = selection["season"], selection["episode"]
        if (not work or len(work) > 160 or len(edition) > 160
                or medium not in ("game", "film", "episode", "audiobook") or (game and medium != "game")
                or (medium != "episode" and (season or episode))
                or any(v and not re.fullmatch("[0-9]{1,4}", v) for v in (season, episode))):
            raise ValueError("Invalid production")
        plan = project_plan.validate(data["plan"], medium=medium) if "plan" in data else None
        if "catalog" in data:
            if selection["evidence"]:
                raise ValueError("Multiple sources")
            selection = {**selection, "evidence": self.verify_work(data["catalog"], selection)}
        elif selection["evidence"]:
            options = self.options(medium, game)
            if not any(
                    row["evidence"] == selection["evidence"] and row["work"] == work
                    and all(not row.get(k) or row[k] == selection[k] for k in ("edition", "season", "episode"))
                    for row in options["choices"]):
                raise ProjectInputError("profileChanged")
        if game and (not self.games or game not in self.games.games):
            raise ValueError("Invalid game")
        source, target = canonical_locale(data["source"]), canonical_locale(data["target"])
        extra = data.get("additional_targets", [])
        if not isinstance(extra, list) or len(extra) > 31 or not all(isinstance(t, str) and len(t) <= 40 for t in extra):
            raise ValueError("Invalid additional languages")
        targets = [target, *(canonical_locale(t) for t in extra)]
        if len(set(targets)) != len(targets):
            raise ProjectInputError("duplicateLanguages")
        folder = local_path(library, _project_dir(selection))
        media = None
        external = reference = None
        if has_external:
            try:
                from .project_external import ImportIssue
                raw, external, reference, original = self.external.prepare(data["external"])
            except ImportIssue as exc:
                raise ProjectInputError(exc.code) from exc
            except (OSError, ValueError, KeyError) as exc:
                raise ProjectInputError("externalChanged") from exc
        elif has_track:
            from said.dialogue.readers import PROJECT_VIDEO
            captions = bool(plan and "subtitles" in plan["goals"]
                            and set(plan["goals"]) <= {"subtitles","translate"})
            script = isinstance(data["track"],dict) and "script" in data["track"]
            voice = bool(plan and "voice" in plan["goals"] and medium!="audiobook"
                         and self.media and any(t["type"]=="video" for t in self.media["tracks"]))
            game_voice = voice and not set(plan["goals"]) & {"text","texture"}
            if medium == "game" and (not (captions or game_voice) or not self.media_path
                    or self.media_path.suffix.lower() not in PROJECT_VIDEO
                    or not any(t["type"]=="video" for t in (self.media or {}).get("tracks",[]))):
                raise ProjectInputError("gameVideo")
            if script:
                raw, media = self._video_script(data["track"],source,folder,rollback,plan,medium)
            else:
                raw, media = self._track_source(data["track"], source, folder, rollback,
                                                audiobook=medium == "audiobook", captions=captions or voice)
            if raw is None:
                return media
            if voice:
                media["voice_cues"] = len(data["track"].get("script",[]))
        else:
            raw = data["text"].encode("utf-8")
            if len(raw) > 120 * 1024:
                raise ValueError("Source too large")
        try:
            rows, _ = job._parse_source("source.json", "json", raw)
        except (ValueError, TextJobError, RecursionError) as exc:
            raise ProjectInputError("mediaInvalid" if has_track else "sourceJSON") from exc
        if not rows:
            raise ProjectInputError("mediaInvalid" if has_track else "sourceEmpty")
        if len({row[0] for row in rows}) != len(rows):
            raise ProjectInputError("sourceIDs")
        # Browser edits cannot accept an empty target, even to preserve an
        # intentional blank. Do not silently drop IDs or create partial jobs.
        if not has_track and any(not text.strip() for _, _, _, text in rows):
            raise ProjectInputError("sourceBlank")
        imported = external.pop("dubforge", None) if external else None
        if imported and (imported["summary"]["source"] != source or imported["summary"]["target"] != target):
            raise ProjectInputError("externalDirection")
        if reference and external["reference_locale"] not in targets:
            raise ProjectInputError("externalLocale")
        if not media or not media.get("spoken_reference"):
            folder.mkdir(parents=True, exist_ok=False)
        path = folder / "source.json"
        atomic_new(path, lambda tmp: tmp.write_bytes(raw))
        record = {"schema": "said.ui.start.v1", "selection": selection, "layout": "locale-v1", "target": target}
        if request_id:
            record.update(import_id=request_id, import_sha256=signature)
        reference_path = None
        if reference:
            locale = external["reference_locale"]
            reference_path = folder / ("reference-" + locale + ".json")
            atomic_new(reference_path, lambda tmp: tmp.write_bytes(reference))
        if imported:
            from .dubforge_import import encode
            from said.core.provenance import hash_bytes as digest
            payload = encode(imported)
            atomic_new(folder / "dubforge.json", lambda tmp: tmp.write_bytes(payload))
            external["map_sha256"] = digest(payload)
        if external:
            annotations = external.pop("unit_notes", None)
            if annotations:
                notes = folder / "xliff-notes.json"
                atomic_new(notes, lambda tmp: tmp.write_bytes(annotations.encode("utf8")))
                external["notes_sha256"] = hash_file(notes)
            record["external"] = external
        if binding:
            record["disc"] = binding
        if media:
            pin = media.get("clock",{}).get("container_sha256") or hash_file(self.media_path)
            if self._media_revision()!=media["revision"]:
                raise ProjectInputError("mediaChanged")
            media["container_sha256"] = pin
            record["media"] = {**media, "chapters": self.media.get("chapters", [])}
        if len(targets) > 1:
            record["targets"] = targets
        checksum = hash_file(path)
        created = {}
        for index, language in enumerate(targets):
            root = self._job_root(folder, index, record)
            options = {}
            if reference_path and language == external["reference_locale"]:
                options["reference"] = reference_path
            create_job(root, path, "json", source, language, expected_source_sha256=checksum, **options)
            ws = self._workspace(folder, record, index)
            created[ws.id] = ws
            if edition and (medium != "episode" or (season and episode)):
                production = {"work": work, "edition": edition, "medium": medium}
                if medium == "episode":
                    production.update(season=season, episode=episode)
                bible_workspace.save(ws, {"version": bible_workspace.describe(ws)["version"],
                                          "operation": "snapshot", "document": {
                                              "schema": "said.bible.snapshot.v1", "production": production,
                                              "entries": [], "units": {}}})
            if plan:
                project_plan.save(root, plan, 0)
        write_receipt(folder / "start.json", record, create_only=True)
        rollback.pop_all()  # start.json now owns the private WAV, including after a restart.
        if external:
            self.originals[folder] = original
        self.locations.register(folder,created)
        for ws in created.values():
            try:
                self.locations.workspace_id(folder,ws,self.read_only)
            except (OSError,ValueError):
                self.locations.unindexed += 1
        self.workspaces.update(created)
        return {"workspace": next(iter(created))}
