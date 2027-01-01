"""One server-owned game dialogue batch. Commit each line independently."""
import base64
import io
import hashlib
import json
from pathlib import Path
from ..core.jobs import project_lock, write_receipt, JobLockedError
import subprocess
import threading
import wave


def reference(wav, words, locale=None):
    with wave.open(io.BytesIO(wav)) as stream:
        if not 1 <= stream.getnframes() / stream.getframerate() <= 15:
            raise ValueError("invalid_reference")
        raw = None
        if stream.getparams()[:3] == (1,2,16000):
            raw = stream.readframes(stream.getnframes())
            if len(raw) != stream.getnframes()*2:
                raise ValueError("invalid_reference")
    if raw is None:
        raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "wav", "-i", "pipe:0",
                              "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
                             input=wav, capture_output=True, check=True, timeout=30).stdout
    if not 32000 <= len(raw) <= 480000:
        raise ValueError("invalid_reference")
    ref = dict(pcm=base64.b64encode(raw).decode("ascii"), words=words, scene=True, target_locale="de")
    if locale and locale != "auto":
        ref["source_locale"] = locale.replace("_", "-")
    return ref


def guided_reference(disc, audio, source, target, locale):
    from ..native.runtime import scene_direction
    from ..native.meaning_anchors import verified_ending
    from ..text.print_translation import SOURCES, source_key
    from .print_workspace import _local_translation, TranslationUnavailable
    ref = reference(audio,source,locale)
    language = SOURCES.get(source_key(locale))
    if language:
        _, plan = scene_direction(ref,target)
        if plan.get("delivery")=="possible_whisper" and not plan.get("anchor_used"):
            try:
                pair = _local_translation(disc, {"noncommercial":True}, lambda model:
                    verified_ending(source,target,model,language))
                if pair:
                    ref["anchor"] = pair
            except TranslationUnavailable:
                pass
    return ref


LOCALES = ("en","fr","de","ja","it","ko","zh","es","pt","nl","pl")
DEVICES = ("cpu","vulkan","auto")
MAX_REVIEW_LINKS = 10_000


class DialogueBatch:
    def __init__(self):
        self.lock = threading.Lock()
        self.status = {"state":"idle"}
        self.previous = None
        self.stop = threading.Event()

    worker = None
    checkpoint = None

    @staticmethod
    def fingerprint(disc):
        return hashlib.sha256(repr((str(disc.path), sorted(disc.groups.items()))).encode()).hexdigest()

    @staticmethod
    def model_id(setup):
        with setup.lock:
            selected = setup.benchmark_target()
            if selected:
                return selected[1]
            provider = setup.provider
            if setup.drama_install["state"]=="idle" and provider and provider.checked_model():
                return provider.artifact.sha256
            return None

    def attach(self, server, root):
        """Resume only in the default local library. A user stop always wins."""
        from .workspaces import local_path
        from ..core.model_setup import _local_path
        if not server.disc or not server.disc.picker or server.model_setup.read_only:
            return
        self.checkpoint = local_path(root,"dialogue-resume.json")
        if not self.checkpoint.exists():
            return
        try:
            if self.checkpoint.stat().st_size > 1024 * 1024:
                raise ValueError("invalid checkpoint")
            doc = json.loads(self.checkpoint.read_bytes())
            if not isinstance(doc,dict) or doc.get("state") not in ("running","done","stopped"):
                return
            if (doc.get("schema")!=1 or doc.get("operation") not in ("prepare","render")
                    or type(doc.get("done")) is not int or doc["done"]<0
                    or type(doc.get("total")) is not int or doc["done"]>doc["total"]
                    or type(doc.get("review")) is not int or not 0<=doc["review"]<=doc["done"]
                    or doc.get("locale") not in LOCALES or doc.get("backend","cpu") not in DEVICES
                    or not isinstance(doc.get("issues"),list) or len(doc["issues"])>min(MAX_REVIEW_LINKS,doc["review"])
                    or any(not isinstance(issue,list) or len(issue)!=3 or type(issue[0]) is not int
                           or type(issue[1]) is not int or not 0<=issue[1]<doc["done"]
                           or issue[2] not in ("translation","ending","timing","invalid_reference",
                               "voice_length","voice_language","voice_review","no_speech","invalid_spoken_text")
                           for issue in doc["issues"])):
                raise ValueError("invalid checkpoint")
            if not isinstance(doc.get("path"),str) or not Path(doc["path"]).is_absolute():
                raise ValueError("invalid origin")
            if doc["state"]!="running":
                # Never reopen a finished game's path or run its worker on startup.
                report={k:doc[k] for k in ("state","operation","done","total","review","issues","locale")}
                report.update(backend=doc.get("backend","cpu"),historical=True)
                if doc.get("last_device") in ("cpu","vulkan"):
                    report["last_device"]=doc["last_device"]
                if doc.get("cpu_fallback") is True:
                    report["cpu_fallback"]=True
                self.previous=(doc["inventory"],report)
                return
            path = Path(_local_path(doc["path"]))
            if not path.is_dir() or path.parent==path:
                raise ValueError("folder unavailable")
            disc = server.disc.open(path)
            if self.fingerprint(disc)!=doc["inventory"]:
                raise ValueError("source changed")
            if doc["operation"]=="render" and not doc.get("model"):
                raise ValueError("model missing")
            server.disc.current=disc
            self.action(server,dict(revision=disc.revision,dialogue_batch=doc["operation"],
                                    locale=doc["locale"]),resume=doc)
        except (ValueError,TypeError,KeyError,OSError,RuntimeError):
            self.status={"state":"blocked"}

    def save(self, state):
        if self.checkpoint:
            write_receipt(self.checkpoint,dict(self.status, state=state, **self.binding), full_snapshot=True)

    def action(self, server, data, *, resume=None):
        op = data["dialogue_batch"]
        revision = data.get("revision")
        disc = server.disc
        backend = (resume or data).get("backend","cpu")
        if (backend not in DEVICES or set(data)-{"backend"} != {"dialogue_batch","revision","locale"} or not disc.picker
                or not disc.current or not disc.current.folder or disc.current.revision != revision
                or data["locale"] not in LOCALES):
            raise ValueError("disc_changed")
        with self.lock:
            same = self.status.get("revision") == revision
            busy = self.status["state"] == "running"
            if op in ("status","stop"):
                if not same:
                    if (op=="status" and not busy and self.previous
                            and self.previous[0]==self.fingerprint(disc.current)):
                        return dict(self.previous[1],revision=revision)
                    return {"state":"idle"}
                if busy and op == "stop":
                    self.stop.set()
                    self.save("stopped")
            elif op in ("prepare","render") and not busy and not server.retiring.is_set():
                self.previous = None
                self.stop.clear()
                self.status = dict(state="running",revision=revision,operation=op,done=0,total=0,
                                   review=0,issues=[],locale=data["locale"],backend=backend)
                if resume:
                    for field in ("done","total","review","issues"):
                        self.status[field]=resume[field]
                    if resume.get("last_device") in ("cpu","vulkan"):
                        self.status["last_device"]=resume["last_device"]
                    if resume.get("cpu_fallback") is True:
                        self.status["cpu_fallback"]=True
                if self.checkpoint:
                    selected = (resume["model"] if resume else self.model_id(server.model_setup)) if op=="render" else None
                    self.binding=dict(schema=1,path=str(disc.current.path),
                                      inventory=self.fingerprint(disc.current),
                                      model=selected)
                worker = threading.Thread(target=self.run,args=(server,revision,op,data["locale"]),
                                          name="said-dialogue-batch",daemon=False)
                try:
                    self.worker=worker
                    worker.start()
                except RuntimeError:
                    self.status["state"]="failed"
                    raise
            else:
                raise ValueError("disc_busy")
            return dict(self.status,issues=list(self.status["issues"]))

    def run(self, server, revision, op, locale):
        from contextlib import nullcontext
        guard = project_lock(self.checkpoint.parent/"dialogue-worker", "batch", write_status=False) if self.checkpoint else nullcontext()
        try:
            with guard:
                with self.lock:
                    self.save("stopped" if self.stop.is_set() else "running")
                if self.checkpoint and op=="render":
                    from ..core.model_setup import wait_for_model_check
                    wait_for_model_check(server.model_setup.restore_check,
                                         lambda: self.stop.is_set() or server.retiring.is_set())
                    if not server.retiring.is_set() and not self.stop.is_set() and (
                            not self.binding["model"] or self.model_id(server.model_setup)!=self.binding["model"]):
                        with self.lock:
                            self.status.update(state="failed",error="model_not_ready")
                        return
                self.process(server,revision,op,locale)
        except (JobLockedError,OSError,ValueError):
            with self.lock:
                self.status.update(state="failed",error="storage_error")

    def process(self, server, revision, op, locale):
        from .text_editor import render_preview, render_with_device
        def call(**kw):
            return server.disc.action(dict(revision=revision, **kw))
        def stopping():
            return self.stop.is_set() or server.retiring.is_set()
        state = "failed"
        try:
            offset = self.status["done"]
            while not stopping():
                page = call(voices=offset)
                with self.lock:
                    self.status["total"] = page["total"]
                for row in page["rows"]:
                    if stopping():
                        break
                    key = row["id"]
                    source, target = row.get("source") or "", row.get("target") or ""
                    reason = None
                    try:
                        if op == "prepare":
                            if not source or not target:
                                saved = call(line=key,version=row.get("version",0),source=source,
                                             target=target,prepare=locale)
                                if not saved["target"]:
                                    reason="translation"
                        elif not source or not target:
                            reason="translation"
                        else:
                            if self.checkpoint and self.model_id(server.model_setup)!=self.binding["model"]:
                                raise ValueError("model_not_ready")
                            audio = base64.b64decode(call(voice=key)["wav"],validate=True)
                            def current():
                                fresh = call(voices=offset)["rows"]
                                return any(r["id"]==key and r.get("version",0)==row.get("version",0)
                                           and r.get("source")==source and r.get("target")==target
                                           for r in fresh)
                            ref = guided_reference(server.disc,audio,source,target,locale)
                            take, code, device, fallback = render_with_device(server,self.status.get("backend","cpu"),
                                lambda selected: render_preview(server,server.model_setup,target,selected,
                                    current,ref,str(key)),stopping)
                            if code == 200:
                                with self.lock:
                                    self.status["last_device"] = device
                                    if fallback:
                                        self.status["cpu_fallback"] = True
                            if code != 200:
                                if stopping() and take.get("error")=="vulkan_unavailable":
                                    break
                                raise ValueError(take["error"])
                            if take["reached_limit"]:
                                reason="ending"
                            elif abs(take["samples"]/take["rate"] - take["window_ms"]/1000) > .08:
                                reason="timing"
                    except ValueError as exc:
                        reason = str(exc)
                        if reason not in ("invalid_reference","voice_length","voice_language",
                                          "voice_review","no_speech","invalid_spoken_text"):
                            raise
                    with self.lock:
                        self.status["done"] += 1
                        if reason:
                            self.status["review"] += 1
                            if len(self.status["issues"]) < MAX_REVIEW_LINKS:
                                # Resume may begin mid-page. Store the UI page containing this line.
                                position = self.status["done"] - 1
                                self.status["issues"].append([key,position-position%50,reason])
                        self.save("stopped" if self.stop.is_set() else "running")
                offset += len(page["rows"])
                if offset >= page["total"] or not page["rows"]:
                    break
            state = "stopped" if stopping() else "done"
        except Exception as exc:
            with self.lock:
                self.status["error"] = str(exc) if str(exc) in (
                    "disc_changed","line_conflict","speech_setup","model_not_ready",
                    "storage_error","stale","disc_busy","vulkan_unavailable") else "batch_failed"
        finally:
            if op == "prepare":
                try:
                    call(voices="release")
                except (ValueError,RuntimeError,OSError):
                    pass
            with self.lock:
                self.status["state"] = state
                self.save("running" if state=="stopped" and not self.stop.is_set() else state)
