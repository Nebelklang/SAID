"""Host-owned model paths and explicit local installation for the SAID UI."""
import json
from importlib.util import find_spec
from http.client import HTTPException
import os
import shutil
from pathlib import Path
from threading import RLock, Thread
from uuid import uuid4

from .jobs import JobLockedError, project_lock, write_receipt
from .model_readiness import (AlphaModelReadiness, Artifact, PinnedDownload, asr_install_supported, asr_preset,
                              drama_presets, install_asr, install_drama, install_reverb, install_texture,
                              reverb_preset, texture_folder)
from .model_scan import ModelScan, marker_status, whisper_candidate
from .texture_models import texture_presets
from . import tiger_assets
from .pack_catalog import plain_path, safe_relative_path
from .packs import store_path
from ..runtime_tune import runtime_tune

MODELS = ("drama3", "asr")
SPEECH_MODELS = (*MODELS, "parakeet")
PARAKEET_FILE = "parakeet-tdt-0.6b-v3.nemo"
PARAKEET_SHA = "3cbdc85877e668ca7b82d0d56770eb1fac76691f55d6b97545e8d61ca588d10d"
FIELDS = ("existing", "install_dir")
SCHEMA = "said.model-setup.v1"
FASTER_WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json")


def hardware_advice(hw):
    """Conservative download shortlist, never a claim about generation speed."""
    ram = getattr(hw, "ram_mib", 0) or 0
    gpu = hw.gpu_mib or 0
    sizes = {p["id"]:p["size"] for p in drama_presets()}
    # Keep one quarter of host RAM outside the mapped weights. Do not add
    # VRAM to RAM: some devices share memory with the host.
    budget = ram * 3 * 1024**2 // 4
    variant = next((key for key in ("q4","q3","q2") if key in sizes and 0 < sizes[key] <= budget), None)
    advice = "unknown" if not ram else "drama3" if variant=="q4" and gpu else "reverb"
    return {"summary": hw.gpu_name or hw.system, "vram_mib": gpu,
            "physical_cores": hw.physical_cores, "ram_mib": ram,
            "threads": runtime_tune.rule_threads(hw) if hw.physical_cores and hw.gpu_mib is not None else None,
            "drama_variant": variant,
            "suggestion": advice, "precision": "fp16" if gpu else "fp32"}


def _local_path(value, *, destination=False):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 1024 or "\0" in value:
        raise ValueError("invalid_model_location")
    path = Path(value.strip()).expanduser()
    if not path.is_absolute() or ".." in path.parts or any(":" in p for p in path.parts[1:]):
        raise ValueError("invalid_model_location")
    if os.name == "nt":
        from ctypes import windll

        if len(path.drive) != 2 or windll.kernel32.GetDriveTypeW(str(path.anchor)) not in (2, 3):
            raise ValueError("invalid_model_location")
    current = path
    while destination and not os.path.lexists(current) and current.parent != current:
        current = current.parent
    for parent in reversed(current.parents):
        plain_path(parent, directory=True)
    if destination:
        plain_path(current, directory=True)
    elif current.is_dir():
        plain_path(current, directory=True)
    else:
        plain_path(current)
    return str(path)


def _read_setup(path):
    plain_path(path)
    state = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(state, dict) or state.get("schema") != SCHEMA
            or type(state.get("revision")) is not int or state["revision"] < 1
            or not isinstance(state.get("models"), dict) or set(state["models"]) not in (set(MODELS), set(SPEECH_MODELS))):
        raise ValueError("invalid_model_setup")
    if state.get("drama_sha256") is not None:
        digest = state["drama_sha256"]
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("invalid_model_setup")
    extra = state.get("texture_paths", {})
    if not isinstance(extra, dict) or type(state.get("configured", True)) is not bool:
        raise ValueError("invalid_model_setup")
    for entry in (*state["models"].values(), *extra.values()):
        if (not isinstance(entry, dict) or set(entry) != set(FIELDS)
                or any(v is not None and not isinstance(v, str) for v in entry.values())):
            raise ValueError("invalid_model_setup")
    return state


def faster_whisper_missing_files(path):
    return [name for name in FASTER_WHISPER_FILES if not (path / name).is_file()]


def _supported_asr_directory(entry):
    try:
        path = _local_path(entry["existing"] or entry["install_dir"])
        if path is not None:
            directory = Path(path)
            if entry["existing"] and directory.name == "model.bin" and directory.is_file():
                directory = directory.parent
            if directory.is_dir() and whisper_candidate(directory, map(Path, FASTER_WHISPER_FILES)):
                return directory
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def _parakeet_path(entry):
    try:
        if not entry.get("existing"):
            return None
        candidate = Path(_local_path(entry["existing"]))
        if candidate.is_dir():
            candidate /= PARAKEET_FILE
        if candidate.suffix.lower() == ".nemo" and plain_path(candidate).st_size == 2509332480:
            return candidate
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def _primary():
    return {"existing": os.environ.get("SAID_PARAKEET_MODEL") or None, "install_dir": None}


def _parakeet_languages():
    """The standalone SDK may have a saved checkpoint but no host adapter."""
    try:
        from game_dubbing_pipeline.adapters.asr.local_parakeet import PARAKEET_V3_LANGUAGES
    except ImportError:
        from ..dialogue.nemo_asr import available, LANGUAGES
        return tuple(sorted(LANGUAGES)) if available() else ()
    return tuple(sorted(PARAKEET_V3_LANGUAGES))


def configured_parakeet():
    path = store_path().parent.absolute() / "model-setup.json"
    try:
        models = _read_setup(Path(_local_path(str(path))))["models"] if os.path.lexists(path) else {}
        model = _parakeet_path(models.get("parakeet", _primary()))
        return model if model and _parakeet_languages() else None
    except (OSError, ValueError, RuntimeError):
        return None


def _fallback():
    return {"existing": os.environ.get("SAID_WHISPER_FALLBACK") or None, "install_dir": None}


def configured_faster_whisper_directory():
    """Resolve the global SAID selection only when it matches the offline adapter."""
    try:
        path = store_path().parent.absolute() / "model-setup.json"
        if not os.path.lexists(path):
            return _supported_asr_directory(_fallback())
        return _supported_asr_directory(_read_setup(Path(_local_path(str(path))))["models"]["asr"])
    except (OSError, RuntimeError, ValueError):
        return None


def _texture_status(pin, entry):
    """Check local file presence only. Never read weights or change the saved path."""
    if not entry["existing"]:
        return "unset"
    try:
        path = Path(_local_path(entry["existing"]))
    except (ValueError, OSError, RuntimeError):
        return "unavailable"
    markers = tuple(Path(m) for m in pin["markers"])
    if not markers:
        return "custom"
    try:
        if path.is_file():
            if len(markers) != 1 or markers[0] != Path(path.name):
                return "custom"
            path = path.parent
        return marker_status(path, markers, pin["files"])
    except (ValueError, OSError):
        pass
    return "incomplete"


def configured_texture_model(key):
    """Resolve only a manually saved input, never a search result or install destination."""
    path = store_path().parent.absolute() / "model-setup.json"
    if not os.path.lexists(path):
        return None
    settings = _read_setup(Path(_local_path(str(path))))
    existing = settings.get("texture_paths", {}).get(key, {}).get("existing")
    return Path(_local_path(existing)) if existing else None


def wait_for_model_check(check, stopping):
    """Wait outside the project lock and leave the shared verifier running on stop."""
    while check and check.is_alive() and not stopping():
        check.join(.25)


class ModelSetup:
    def __init__(self, path, *, base_provider=None, read_only=False):
        self.path = Path(path)
        self.base_provider = base_provider
        self.read_only = read_only
        self.lock = RLock()
        self.hardware = None
        from ..runtime_tune.service import Benchmarks
        self.benchmarks = Benchmarks(self)
        self.settings = {name: dict.fromkeys(FIELDS) for name in MODELS}
        self.settings["parakeet"] = _primary()
        self.settings["asr"] = _fallback()
        self.configured = False
        self.revision = 0
        self.provider = base_provider
        self.checked_files = {}
        self.saved_digest = None
        self.restore_check = None
        self.installing = None
        self.closing = False
        self.asr_install = {"state": "idle"}
        self.drama_install = {"state": "idle"}
        self.texture_install = {"state": "idle"}
        self.reverb_install = {"state": "idle"}
        self.tiger_install = {"state": "idle"}
        from .model_downloads import Downloads
        self.downloads = Downloads(self.path)
        self.downloads.load()
        self.scan = ModelScan()
        self.textures = texture_presets()
        self.texture_paths = {pin["id"]: dict.fromkeys(FIELDS) for pin in self.textures}
        if os.path.lexists(self.path):
            state = _read_setup(self.path)
            self._apply(state)

    def _apply(self, state):
        previous = self.settings["drama3"]["existing"]
        selected = state["models"]["drama3"]["existing"]
        digest = state.get("drama_sha256")
        if digest != self.saved_digest or previous != selected:
            active = self.drama_install
            if (not selected or active.get("path") != selected or
                    not digest or active.get("model_sha256") != digest):
                self.drama_install = {"state":"idle"}
                self.checked_files.pop("drama3", None)
        self.saved_digest = digest
        self.settings = {**state["models"]}
        self.settings.setdefault("parakeet", _primary())
        self.texture_paths.update(state.get("texture_paths", {}))
        self.configured, self.revision = state.get("configured", True), state["revision"]

    def _sync_settings(self):
        if not os.path.lexists(self.path):
            return
        state = _read_setup(self.path)
        if state["revision"] != self.revision:
            self._apply(state)
            self.start()

    @property
    def needs_input(self):
        with self.lock:
            self._sync_settings()
            return not self.configured

    def _provider_from_settings(self):
        base = self.base_provider
        stored = self.settings["drama3"]
        if not any(stored.values()):
            return base
        if base is None:
            base = AlphaModelReadiness(self.path.parent / "models", None, None)
        try:
            existing = _local_path(stored["existing"])
            destination = _local_path(stored["install_dir"], destination=True)
            if existing is not None and Path(existing).is_dir():
                candidate = Path(existing) / base.filename
                if candidate.is_file():
                    existing = _local_path(str(candidate))
                else:
                    found = []
                    for entry in Path(existing).glob("*.gguf"):
                        found.append(entry)
                        if len(found) > 1:
                            break
                    if len(found) != 1:
                        return None
                    existing = _local_path(str(found[0]))
        except (OSError, RuntimeError, ValueError):
            return None
        return base.for_locations(existing=existing, destination=destination, install=False)

    def start(self):
        with self.lock:
            if not self.downloads.started and not self.read_only:
                self.downloads.started = True
                for row in self.downloads.rows:
                    if row["state"]=="installing" or row.get("retry"):
                        row["state"]="paused" if row.get("pausing") else "queued"
                self._start_next()
            self.provider = self._provider_from_settings()
            if (self.saved_digest and self.settings["drama3"]["existing"] and
                    (self.provider is None or self.provider.artifact.sha256 != self.saved_digest)):
                self.provider = None
                if self.drama_install["state"] == "idle":
                    job = {"state":"installing", "kind":"drama3", "variant":"local",
                           "checking":True, "single":True, "done":0, "total":0}
                    self.drama_install = job
                    target = Path(self.settings["drama3"]["existing"])
                    self.restore_check = Thread(target=self._check_files,
                        args=(job, target, (), self.saved_digest), name="said-restore-model", daemon=True)
                    self.restore_check.start()
                return
            if self.provider is not None:
                check = Thread(target=self.provider.prepare_standard, name="said-model-check", daemon=True)
                if self.saved_digest and self.drama_install["state"] == "idle":
                    self.restore_check = check
                check.start()

    def model_presets(self):
        with self.lock:
            self._sync_settings()
            return self.provider() if self.provider is not None else {"standard": "unmeasured"}

    def _refresh_checks(self):
        for kind, (job, stamps) in list(self.checked_files.items()):
            try:
                if all(PinnedDownload.unchanged(Path(_local_path(str(path))), stamp) for path, stamp in stamps):
                    continue
            except (OSError, ValueError, RuntimeError):
                pass
            job.update(state="check_stale", checking=True)
            job.pop("path", None)
            del self.checked_files[kind]

    def benchmark_target(self):
        self._refresh_checks()
        job = self.drama_install
        if job.get("state") in {"installed", "checked", "identified"} and job.get("model_sha256"):
            return Path(job["path"]), job["model_sha256"], job["variant"]
        return None

    def describe(self):
        with self.lock:
            self._refresh_checks()
            if self.hardware is None:
                hw = runtime_tune.detect()
                self.hardware = hardware_advice(hw)
            presets = self.model_presets()
            model = {}
            for name, entry in self.settings.items():
                state = "configured" if any(entry.values()) else "unconfigured"
                if name == "drama3" and presets.get("standard") == "available":
                    state = "available"
                elif name == "drama3" and self.provider is not None:
                    if self.provider.model_file_available():
                        state = "installed"
                    elif self.provider.status()["standard"]["reason"] in {"unmeasured", "checking", "downloading"}:
                        state = "checking"
                    elif presets.get("standard") == "unavailable" and any(entry.values()):
                        state = "unavailable"
                if name == "asr":
                    # Discovery only. A model folder cannot supply missing interpreter packages.
                    entry = {**entry, "adapter_available": all(find_spec(package) is not None
                             for package in ("faster_whisper","ctranslate2"))}
                    if _supported_asr_directory(entry) is not None:
                        state = "asr_ready"
                    elif entry["existing"]:
                        state = "unavailable"
                if name == "parakeet":
                    path = _parakeet_path(entry)
                    if entry["existing"]:
                        state = "asr_ready" if path else "unavailable"
                    entry = {**entry, "resolved": str(path) if path else None}
                    languages = _parakeet_languages()
                    entry["adapter_available"] = bool(languages)
                    if languages:
                        entry["languages"] = list(languages)
                    elif path:
                        state = "unavailable"
                model[name] = {**entry, "state": state}
            if self.installing is not None and not self.installing.is_alive():
                self.installing = None
            supported = list(MODELS) if asr_install_supported() else []
            queue = []
            for row in self.downloads.rows:
                try:
                    current = self._matches_catalogue(row)
                except (KeyError, ValueError):
                    current = False
                queue.append({**{k:v for k,v in row.items() if k not in ("stamps", "pin")},
                              "current":current})
            return {"hardware": self.hardware, "models": model, "revision": self.revision,
                    "download_queue":queue, "queue_version":self.downloads.version,
                    "drama_selection_saved": bool(self.saved_digest and
                        self.drama_install.get("model_sha256") == self.saved_digest and
                        self.drama_install.get("path") == self.settings["drama3"]["existing"]),
                    "model_check": not self.read_only,
                    "reverb_presets": [reverb_preset(p) for p in ("fp16", "fp32")],
                    "reverb_install": dict(self.reverb_install),
                    "speech_runtime": {"standard": presets.get("standard") == "available",
                                       "fast": presets.get("fast") == "available"},
                    "installation_supported": supported if not self.read_only else [],
                    "suggested_folder": str(self.path.parent.absolute() / "models"),
                    "drama_presets": drama_presets(), "drama_install": dict(self.drama_install),
                    "asr_preset": asr_preset(), "asr_install": dict(self.asr_install),
                    "texture_presets": self.textures, "texture_paths": dict(self.texture_paths),
                    "texture_status": {pin["id"]: _texture_status(pin, self.texture_paths[pin["id"]])
                                       for pin in self.textures},
                    "texture_install": dict(self.texture_install), "model_scan": self.scan.describe(),
                    "read_only": self.read_only}

    def inventory(self):
        """Expose current paths separately from download destinations and available presets."""
        with self.lock:
            snapshot = self.describe()
            asr = _supported_asr_directory(self.settings["asr"])
            snapshot["models"]["asr"]["resolved"] = str(asr) if asr else None
            provider = self.provider
            if isinstance(provider, AlphaModelReadiness):
                row = snapshot["models"]["drama3"]
                row["preset"] = provider.filename
                if row["state"] == "available":
                    model, runtime, _ = provider.preview_inputs()
                    row.update(resolved=str(model), runtime=str(runtime))
            return snapshot

    def _install(self, parent, job, variant, texture=None):
        def report(done):
            with self.lock:
                job["done"] = done
                if self.closing and not job.get("pausing"):
                    raise RuntimeError("download_interrupted")
                if job.get("pausing"):
                    raise RuntimeError("download_paused")

        result = {"state": "failed"}
        try:
            if job.get("kind") == "tiger":
                path = tiger_assets.install(parent,report)
            elif job.get("kind") == "reverb":
                path = install_reverb(parent, variant, report)
            elif texture is not None:
                path = install_texture(parent, texture, report)
            else:
                path = install_drama(parent, variant, report) if variant else install_asr(parent, report)
            result = {"state": "installed", "path": str(path), "done": job["total"]}
            kind = job["kind"]
            _, entries = self._catalogue_entry(kind, variant)
            paths = [path] if kind == "drama3" else [path / x["filename"] for x in entries]
            stamps = [(p, PinnedDownload.stamp(p)) for p in paths]
            result["stamps"] = {entry["filename"]:list(stamp) for entry,(_,stamp) in zip(entries,stamps)}
            if kind == "drama3":
                result["model_sha256"] = entries[0]["sha256"]
            with self.lock:
                self.checked_files[kind] = job, stamps
        except (FileExistsError, JobLockedError):
            result = {"state": "occupied"}
        except (OSError, ValueError, RuntimeError, HTTPException) as exc:
            result = {"retry":str(exc)=="download_interrupted" or isinstance(exc,(ConnectionError,TimeoutError,HTTPException))
                      or isinstance(exc, OSError) and hasattr(exc,"reason"),
                      "state": {"download_hash_mismatch": "checksum", "download_paused":"paused",
                                "insufficient_disk_space": "space", "resume_not_supported": "resume",
                                "resume_range_mismatch": "resume"}.get(str(exc), "failed")}
        finally:
            with self.lock:
                job.update(result)
                self.installing = None
                if job.get("cancel") and job["state"] in ("paused","failed"):
                    try:
                        self._remove_download(job)
                    except (OSError,ValueError,RuntimeError):
                        job["state"]="blocked"
                self.downloads.save()
                self._start_next()

    def _catalogue_entry(self, name, variant):
        if name == "tiger" and variant == "tiger-dnr":
            pin = tiger_assets.preset()
            return pin["folder"], pin["files"]
        if name == "reverb":
            pin = reverb_preset(variant)
            return pin["folder"], pin["files"]
        if name == "asr" and variant is None:
            pin = asr_preset()
            return pin["folder"], pin["files"]
        if name == "drama3":
            pin = next((row for row in drama_presets() if row["id"] == variant), None)
            if pin:
                return pin["folder"], [pin]
        if name == "texture":
            pin = self._texture(variant)
            return texture_folder(pin), pin["files"]
        raise ValueError("invalid_model_setup")

    def _check_files(self, job, target, files, expected=None):
        """Check the selected catalogue version locally, without running a model."""
        result = {"state": "check_failed"}
        try:
            stamps = []
            if job["variant"] == "local" and job["kind"] == "drama3":
                _local_path(str(target))
                digest, stamp = PinnedDownload.fingerprint_gguf(target)
                if expected and digest != expected:
                    result = {"state":"check_mismatch"}
                    return
                stamps.append((target, stamp))
                result = {"state": "identified", "model_sha256": digest, "path": str(target), "done": stamp[2]}
                return
            for entry in files:
                item = Artifact(**{k: entry[k] for k in ("filename", "size", "sha256", "url")})
                path = target if job["single"] else target / item.filename
                result = {"state": "check_missing", "file": item.filename}
                _local_path(str(path))
                if plain_path(path).st_size != item.size:
                    result["state"] = "check_size"
                    return
                result["state"] = "check_mismatch"
                stamp = PinnedDownload(item).verify_local(path)
                stamps.append((path, stamp))
                with self.lock:
                    job["done"] += item.size
            result = {"state": "check_failed"}
            for path, stamp in stamps:
                _local_path(str(path))
                if not PinnedDownload.unchanged(path, stamp):
                    return
            result = {"state": "checked", "path": str(stamps[0][0] if job["kind"] == "drama3" else target)}
            if job["kind"] == "drama3":
                result["model_sha256"] = files[0]["sha256"]
        except (OSError, RuntimeError, ValueError):
            pass
        finally:
            with self.lock:
                if not expected or self.drama_install is job:
                    if result["state"] in {"checked", "identified"}:
                        self.checked_files[job["kind"]] = job, stamps
                    job.update(result)
                if not expected:
                    self.installing = None

    def _inspect(self, payload):
        name, variant = payload["inspect"], payload["variant"]
        if name == "drama3" and variant == "local" and payload["verify"] is True and payload.get("existing"):
            local = Path(_local_path(payload["existing"]))
            if local.suffix.lower() != ".gguf" or plain_path(local).st_size < 8:
                raise ValueError("invalid_model_location")
            folder, files = "", [{"filename": "local.gguf", "size": local.stat().st_size}]
        else:
            folder, files = self._catalogue_entry(name, variant)
        if not files or any(not safe_relative_path(f["filename"]) for f in files):
            raise ValueError("invalid_model_setup")
        verify = payload["verify"]
        if type(verify) is not bool:
            raise ValueError("invalid_model_setup")
        existing = payload.get("existing")
        if existing is not None and not verify:
            raise ValueError("invalid_model_setup")
        parent = Path(_local_path(existing if existing is not None else payload["parent"],
                                  destination=existing is None) or ".")
        if not parent.is_absolute() or parent == parent.parent:
            raise ValueError("invalid_model_location")
        target = parent / folder if existing is None else parent
        single = existing is not None and target.is_file() and len(files) == 1
        if existing is not None and target.is_file() and name == "asr" and target.name == "model.bin":
            target = target.parent
        size = sum(item["size"] for item in files)
        with self.lock:
            self._sync_settings()
            if payload["revision"] != self.revision:
                raise ValueError("model_setup_changed")
            if self.benchmarks.running or (verify and self.installing is not None and self.installing.is_alive()):
                raise ValueError("model_install_running")
            if not verify:
                volume = next(x for x in (parent, *parent.parents) if x.is_dir())
                guard = parent / (("." if name == "drama3" else ".said-") + folder + ".lock")
                partial = False
                if os.path.lexists(guard):
                    plain_path(guard, directory=True)
                    partial = os.path.lexists(guard / "pending")
                return {"target": str(target), "bytes": size, "count": len(files),
                        "free": shutil.disk_usage(volume).free, "occupied": os.path.lexists(target),
                        "partial": partial}
            _local_path(str(target))
            plain_path(target, directory=not single)
            job = {"state": "installing", "checking": True, "kind": name, "variant": variant,
                   "single": single, "total": size, "done": 0}
            if existing is None:
                job["parent"] = str(parent)
            setattr(self, "drama_install" if name == "drama3" else name + "_install", job)
            self.installing = Thread(target=self._check_files, args=(job, target, files),
                                     name="said-model-check", daemon=True)
            self.installing.start()
            return self.describe()

    def _matches_catalogue(self, job):
        from .model_downloads import item
        folder, files = self._catalogue_entry(job["kind"], job["variant"])
        expected = item(job["kind"], job["variant"], job["parent"], folder, files)
        return all(expected[k] == job[k] for k in ("pin", "folder", "release", "total"))

    def close_downloads(self):
        with self.lock:
            self.closing = True
            active = self.installing
        if active is not None:
            active.join()

    def _start_next(self):
        if self.closing:
            return
        if self.installing or self.read_only or self.benchmarks.running or not asr_install_supported():
            return
        for row in self.downloads.rows:
            if row["state"] != "queued":
                continue
            try:
                parent = Path(_local_path(row["parent"], destination=True))
                if not self._matches_catalogue(row) or os.path.lexists(parent / row["folder"]):
                    raise ValueError("model_setup_changed")
                self._validate_destination(parent, row["folder"])
            except (OSError, ValueError, TypeError, KeyError):
                row["state"] = "blocked"
                self.downloads.save()
                continue
            kind, variant = row["kind"], row["variant"]
            texture = self._texture(variant) if kind == "texture" else None
            row.update(state="installing", done=0, begun=True)
            for key in ("pausing", "cancel", "retry"):
                row.pop(key, None)
            self.downloads.save()
            setattr(self, "drama_install" if kind=="drama3" else kind+"_install", row)
            self.installing = Thread(target=self._install, args=(parent,row,variant,texture),
                                     name=f"said-{kind}-install", daemon=True)
            self.installing.start()
            return

    def _validate_destination(self, parent, folder):
        current = _supported_asr_directory(self.settings["asr"])
        references = [Path(value) for row in (*self.settings.values(), *self.texture_paths.values())
                      for value in row.values() if value]
        if (parent == parent.parent or (current and parent.is_relative_to(current))
                or any(ref.is_relative_to(parent / folder) for ref in references)
                or any(os.path.lexists(parent / name) for name in FASTER_WHISPER_FILES)):
            raise ValueError("invalid_model_location")

    def _remove_download(self, row, installed=False):
        from .model_downloads import remove_owned
        name, variant = row["kind"], row["variant"]
        if not self._matches_catalogue(row):
            raise ValueError("model_setup_changed")
        parent = Path(_local_path(row["parent"],destination=True))
        self._validate_destination(parent, row["folder"])
        folder, files = self._catalogue_entry(name,variant)
        pin = (files[0] if name=="drama3" else self._texture(variant) if name=="texture"
               else tiger_assets.preset() if name=="tiger" else reverb_preset(variant) if name=="reverb" else asr_preset())
        if installed or row.get("begun") and row["state"] not in ("occupied","blocked"):
            remove_owned(row, pin, files, installed=installed)
        self.downloads.rows.remove(row)
        key = "drama_install" if name=="drama3" else name+"_install"
        if getattr(self,key) is row:
            setattr(self,key,{"state":"idle"})
            self.checked_files.pop(name,None)

    def _manage_download(self, payload):
        with self.lock:
            self._sync_settings()
            queue = self.downloads
            row = next((r for r in queue.rows if r["id"]==payload["job"]),None)
            if (not row or payload["revision"]!=self.revision or payload["generation"]!=queue.version
                    or queue._read()["version"] != queue.version):
                raise ValueError("model_setup_changed")
            op, state = payload["download"], row["state"]
            if op in ("up","down") and state=="queued":
                pending=[i for i,r in enumerate(queue.rows) if r["state"]=="queued"]
                i=queue.rows.index(row)
                target=pending.index(i)+(1 if op=="down" else -1)
                if not 0 <= target < len(pending):
                    raise ValueError("model_setup_changed")
                j=pending[target]
                queue.rows[i],queue.rows[j]=queue.rows[j],queue.rows[i]
            elif op=="retry" and state not in ("queued","installed","installing"):
                row["state"]="queued"
            elif op=="cancel" and state=="installing" and row["done"]<row["total"]:
                row.update(pausing=True,cancel=True)
            elif op=="cancel" and state not in ("installed","installing"):
                self._remove_download(row)
            elif op=="uninstall" and state=="installed" and not self.benchmarks.running:
                self._remove_download(row,True)
            else:
                raise ValueError("model_setup_changed")
            queue.save()
            self._start_next()
            return self.describe()

    def _begin_install(self, payload, *, describe=True):
        # Installation and path changes are separate, even for the recommended model.
        name = payload["install"]
        variant = payload.get("variant", "q4" if name == "drama3" else None)
        folder, files = self._catalogue_entry(name, variant)
        if name in ("texture", "reverb", "tiger"):
            entry = {"existing": None, "install_dir": payload["parent"]}
        else:
            entry = payload["models"][name]
        if not isinstance(entry, dict) or set(entry) != set(FIELDS):
            raise ValueError("invalid_model_setup")
        chosen = _local_path(entry["install_dir"], destination=True)
        if not chosen:
            raise ValueError("model_install_location_required")
        parent = Path(chosen)
        with self.lock:
            self._sync_settings()
            if payload["revision"] != self.revision:
                raise ValueError("model_setup_changed")
            self._validate_destination(parent, folder)
            if os.path.lexists(parent / folder):
                raise ValueError("model_install_occupied")
            from .model_downloads import item
            job = item(name,variant,parent,folder,files)
            queue = self.downloads
            if queue._read()["version"] != queue.version:
                raise ValueError("model_setup_changed")
            previous = next((r for r in queue.rows if r["folder"]==folder and Path(r["parent"])==parent),None)
            if (self.benchmarks.running or (self.installing and not any(
                    r["state"]=="installing" for r in queue.rows))
                    or previous and previous["state"] in ("queued","installing")):
                raise ValueError("model_install_running")
            if previous:
                queue.rows.remove(previous)
            if len(queue.rows)>=128:
                raise ValueError("model_install_occupied")
            queue.rows.append(job)
            queue.save()
            self._start_next()
            # A background request needs only the queue acknowledgement.
            # Do not probe all hardware and unrelated models under the queue lock.
            return self.describe() if describe else None

    def _texture(self, key):
        for pin in self.textures:
            if pin["id"] == key:
                return pin
        raise ValueError("invalid_model_setup")

    def update(self, payload):
        if self.read_only:
            raise PermissionError("read_only")
        if not isinstance(payload, dict) or type(payload.get("revision")) is not int:
            raise ValueError("invalid_model_setup")
        if set(payload) == {"download","job","generation","revision"}:
            return self._manage_download(payload)
        if set(payload) == {"revision", "inspect", "variant", "parent", "verify", "existing"}:
            return self._inspect(payload)
        if set(payload) == {"revision", "scan"}:
            with self.lock:
                self._sync_settings()
                request = payload["scan"]
                if request == "stop":
                    self.scan.stop.set()
                else:
                    if self.revision != payload["revision"]:
                        raise ValueError("model_setup_changed")
                    if not isinstance(request, list) or not 1 <= len(request) <= 32 or not all(request):
                        raise ValueError("invalid_model_location")
                    roots = [Path(_local_path(path)) for path in request]
                    for root in roots:
                        plain_path(root, directory=True)
                    self.scan.start(roots, drama_presets(), self.textures, FASTER_WHISPER_FILES)
                return self.describe()
        if set(payload) == {"revision", "texture", *FIELDS}:
            key = self._texture(payload["texture"])["id"]
            entry = {"existing": _local_path(payload["existing"]),
                     "install_dir": _local_path(payload["install_dir"], destination=True)}
            return self._save(payload, texture=(key, entry))
        if (set(payload) == {"revision", "install", "variant", "parent"}
                and payload["install"] in ("texture", "reverb") and asr_install_supported()):
            return self._begin_install(payload)
        if set(payload) == {"pause", "revision"}:
            with self.lock:
                job = next((item for item in (self.drama_install, self.texture_install, self.reverb_install, self.asr_install)
                            if item.get("id") and item["id"] == payload["pause"]), {})
                if (type(payload["revision"]) is not int or payload["revision"] != self.revision
                        or job.get("state") != "installing" or job.get("id") != payload["pause"]
                        or job["done"] >= job["total"]):
                    raise ValueError("model_setup_changed")
                job["pausing"] = True
                self.downloads.save()
                return self.describe()
        extra = {"variant"} if payload.get("install") == "drama3" else set()
        if (set(payload) - extra != {"models", "install", "revision"} or type(payload["revision"]) is not int
                or not isinstance(payload["models"], dict) or set(payload["models"]) not in (set(MODELS), set(SPEECH_MODELS))
                or payload["install"] not in (None, *MODELS)):
            raise ValueError("invalid_model_setup")
        if payload["install"]:
            if not asr_install_supported():
                raise ValueError("invalid_model_setup")
            return self._begin_install(payload)
        models = {}
        for name in SPEECH_MODELS:
            if name not in payload["models"]:
                models[name] = self.settings[name]
                continue
            entry = payload["models"][name]
            if not isinstance(entry, dict) or set(entry) != set(FIELDS):
                raise ValueError("invalid_model_setup")
            if name == "parakeet" and entry["install_dir"] is not None:
                raise ValueError("invalid_model_setup")
            existing = _local_path(entry["existing"])
            if name == "drama3" and existing and Path(existing).is_file() and Path(existing).suffix.casefold() != ".gguf":
                raise ValueError("invalid_model_location")
            models[name] = {"existing": existing, "install_dir": _local_path(entry["install_dir"], destination=True)}
        return self._save(payload, models=models)

    def _save(self, payload, *, models=None, texture=None):
        with self.lock:
            if payload["revision"] != self.revision:
                raise ValueError("model_setup_changed")
            if self.installing is not None and self.installing.is_alive():
                raise ValueError("model_install_running")
            try:
                guard = _local_path(str(self.path.parent / ".model-setup-lock"), destination=True)
                with project_lock(guard, "model-setup", write_status=False):
                    self._sync_settings()
                    if payload["revision"] != self.revision:
                        raise ValueError("model_setup_changed")
                    revision = self.revision + 1
                    paths = dict(self.texture_paths)
                    if texture:
                        paths[texture[0]] = texture[1]
                    state = {"schema": SCHEMA, "models": models or self.settings, "revision": revision,
                             "texture_paths": paths, "configured": self.configured or models is not None}
                    state["drama_sha256"] = None
                    selected = state["models"]["drama3"]["existing"]
                    self._refresh_checks()
                    current = self.drama_install
                    if (models and selected and current.get("path") == selected
                            and current["state"] == "identified"):
                        state["drama_sha256"] = current["model_sha256"]
                    elif self.saved_digest and selected == self.settings["drama3"]["existing"]:
                        state["drama_sha256"] = self.saved_digest
                    write_receipt(self.path, state)
                    self._apply(state)
            except JobLockedError as exc:
                raise ValueError("model_setup_changed") from exc
            if models is not None:
                self.start()
            return self.describe()
