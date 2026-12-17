"""One server-owned game dialogue batch. Commit each line independently."""
import base64
import io
import subprocess
import threading
import wave


def reference(wav, words):
    with wave.open(io.BytesIO(wav)) as stream:
        if not 1 <= stream.getnframes() / stream.getframerate() <= 15:
            raise ValueError("invalid_reference")
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "wav", "-i", "pipe:0",
                          "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
                         input=wav, capture_output=True, check=True, timeout=30).stdout
    if not 32000 <= len(raw) <= 480000:
        raise ValueError("invalid_reference")
    return dict(pcm=base64.b64encode(raw).decode("ascii"), words=words, scene=True, target_locale="de")


def guided_reference(disc, audio, source, target, locale):
    from ..native.runtime import scene_direction
    from ..native.meaning_anchors import verified_ending
    from ..text.print_translation import SOURCES, source_key
    from .print_workspace import _local_translation, TranslationUnavailable
    ref = reference(audio,source)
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


class DialogueBatch:
    def __init__(self):
        self.lock = threading.Lock()
        self.status = {"state":"idle"}
        self.stop = threading.Event()

    def action(self, server, data):
        op = data["dialogue_batch"]
        revision = data.get("revision")
        disc = server.disc
        if (set(data) != {"dialogue_batch","revision","locale"} or not disc.picker
                or not disc.current or not disc.current.folder or disc.current.revision != revision
                or data["locale"] not in ("en","fr","de","ja","it","ko","zh","es","pt","nl","pl")):
            raise ValueError("disc_changed")
        with self.lock:
            same = self.status.get("revision") == revision
            busy = self.status["state"] == "running"
            if op in ("status","stop"):
                if not same:
                    return {"state":"idle"}
                if busy and op == "stop":
                    self.stop.set()
            elif op in ("prepare","render") and not busy and not server.retiring.is_set():
                self.stop.clear()
                self.status = dict(state="running",revision=revision,operation=op,done=0,total=0,
                                   review=0,issues=[],locale=data["locale"])
                worker = threading.Thread(target=self.run,args=(server,revision,op,data["locale"]),
                                          name="said-dialogue-batch",daemon=False)
                try:
                    worker.start()
                except RuntimeError:
                    self.status["state"]="failed"
                    raise
            else:
                raise ValueError("disc_busy")
            return dict(self.status,issues=list(self.status["issues"]))

    def run(self, server, revision, op, locale):
        from .text_editor import render_preview
        def call(**kw):
            return server.disc.action(dict(revision=revision, **kw))
        def stopping():
            return self.stop.is_set() or server.retiring.is_set()
        state = "failed"
        try:
            offset = 0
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
                            audio = base64.b64decode(call(voice=key)["wav"],validate=True)
                            def current():
                                fresh = call(voices=offset)["rows"]
                                return any(r["id"]==key and r.get("version",0)==row.get("version",0)
                                           and r.get("source")==source and r.get("target")==target
                                           for r in fresh)
                            take, code = render_preview(server,server.model_setup,target,"cpu",
                                current,guided_reference(server.disc,audio,source,target,locale),str(key))
                            if code != 200:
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
                            if len(self.status["issues"]) < 500:
                                self.status["issues"].append([key,offset,reason])
                offset += len(page["rows"])
                if offset >= page["total"] or not page["rows"]:
                    break
            state = "stopped" if stopping() else "done"
        except Exception as exc:
            with self.lock:
                self.status["error"] = str(exc) if str(exc) in (
                    "disc_changed","line_conflict","speech_setup","model_not_ready",
                    "storage_error","stale","disc_busy") else "batch_failed"
        finally:
            if op == "prepare":
                try:
                    call(voices="release")
                except (ValueError,RuntimeError,OSError):
                    pass
            with self.lock:
                self.status["state"] = state
