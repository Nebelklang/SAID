"""Browser view of the existing text inventory, validation and acceptance service."""
from ..core import bible
from ..core.jobs import JobLockedError, project_lock
from ..text import job
from ..text.migration import read_state
from .mod_text_check import inspect_line
from .progress import text_config


# A progress refresh can be verifying the same export when the editor opens.
# Wait only for this process. A writer must still match the revision under lock.
_EDITOR_WAIT = 2.0
_DRAFT_CHECK = 1


def _draft_language(root):
    from ..text.print_translation import source_key
    config = job.config(root)
    if config["target_locale"].lower().split("-")[0] == "de":
        return source_key(config["source_locale"])


def _suggestions(root, rows, additions=None, *, failures=None, issues=None):
    """Keep proposals separate from accepted wording, bound to the exact timed source."""
    from ..text.print_translation import REVISION
    from ..core.provenance import hash_json
    from ..core.jobs import write_receipt
    from .workspaces import local_path, document

    config = job.config(root)
    key = hash_json([config["source"]["sha256"], config["source_locale"], config["target_locale"], REVISION])
    # Stable buckets also work for filtered lists and changed page offsets.
    buckets = {}
    for row in rows:
        digest = hash_json([row["id"],row["source"]])
        buckets.setdefault(digest[:2], {})[digest] = row["id"]
    result = {}
    for bucket, ids in buckets.items():
        relative = f".subtitle-drafts/{key}/{bucket}.json"
        data = document(root, relative, {})
        if not isinstance(data, dict):
            raise ValueError("Invalid subtitle cache")
        updates = {}
        for digest, ident in ids.items():
            value = data.get(digest)
            if isinstance(value, dict):
                reason = value.get("issue")
                if issues is not None and value.get("check") == _DRAFT_CHECK and reason in ("too_long", "reserved_tokens", "incomplete", "empty"):
                    issues[ident] = reason
                value = None
            if value is None:
                if additions and ident in additions:
                    updates[digest] = value = additions[ident]
                elif failures and ident in failures:
                    updates[digest] = {"issue": failures[ident], "check": _DRAFT_CHECK}
            if isinstance(value, str) and 0 < len(value) <= 16000:
                result[ident] = value
        if updates:
            write_receipt(local_path(root, relative), updates)
    return result


def _local_draft(handler, root, data):
    from . import print_workspace as mt
    from ..text.print_translation import MAX_PARAGRAPH, REVISION, SOURCES
    batch = data["action"] == "subtitle_drafts"
    field = "ids" if batch else "id"
    ids = data.get(field) if batch else [data.get(field)]
    if (set(data) != {"action", field, "revision", "noncommercial"}
            or data["noncommercial"] is not True or not isinstance(ids, list)
            or not 1 <= len(ids) <= 20 or not all(isinstance(k, str) for k in ids)
            or len(set(ids)) != len(ids)):
        return handler.json({"error":"invalid_body"},400)
    with project_lock(root,"web-text-draft",write_status=False,thread_wait=_EDITOR_WAIT):
        revision = job.export_revision(root)
        if revision != data["revision"] or not job.status(root)["source_fresh"]:
            return handler.json({"error":"stale"},409)
        language = _draft_language(root)
        saved = read_state(root,"translations")["translations"] if batch else {}
        requested = set(ids)
        rows = {r["id"]:r for r in job.rows(root) if r["id"] in requested}
        if (not language or len(rows) != len(ids) or any(
                row.get("tokens") or not row["source"].strip() or len(row["source"]) > MAX_PARAGRAPH
                or batch and (key in saved or row.get("reference")) for key,row in rows.items())):
            return handler.json({"error":"unsupported_line"},422)
        sources = [rows[key]["source"].strip() for key in ids]
    if not mt._gate.acquire(False):
        return handler.json({"error":"busy"},429)
    try:
        from ..core import diagnostics
        rejected = {}
        with diagnostics.job("translate") as run:
            run.step("translate")
            value = mt._local_translation(getattr(handler.server, "browser_projects", None) or handler.server,
                data, lambda model: model.translate(sources, source_language=SOURCES[language],
                                                    target_language="deu_Latn", **({"rejected": rejected} if batch else {})))
    except mt.TranslationUnavailable as exc:
        return handler.json({"error":"translation_unavailable", **exc.details},422)
    finally:
        mt._gate.release()
    with project_lock(root,"web-text-draft",write_status=False,thread_wait=_EDITOR_WAIT):
        if revision != job.export_revision(root) or language != _draft_language(root) or not job.status(root)["source_fresh"]:
            return handler.json({"error":"stale"},409)
        if batch:
            pairs = list(zip(ids, sources, strict=True))
            answers = _suggestions(root, rows.values(),
                                   {k:value[s] for k,s in pairs if s not in rejected},
                                   failures={k:rejected[s] for k,s in pairs if s in rejected})
            return handler.json({"revision":revision, "model_revision":REVISION, "language":language,
                                 "items":[{"id":key,"draft":answers[key]} for key in ids if key in answers],
                                 "skipped":[{"id":k,"reason":rejected[s]} for k,s in pairs
                                            if k not in answers and s in rejected]})
    result = {"revision":revision, "model_revision":REVISION, "language":language}
    answers = [{"id":key,"draft":value[source]} for key,source in zip(ids,sources,strict=True)]
    return handler.json({**result, **answers[0]})


def speech_backend(server, selected):
    if selected != "auto":
        return selected
    return "vulkan" if getattr(server,"last_speech_backend",None) == "vulkan" else "cpu"


def render_with_device(server, selected, render, stopping):
    backend = speech_backend(server, selected)
    take, status = render(backend)
    fallback = False
    if backend == "vulkan" and status == 409 and take.get("error") == "vulkan_unavailable":
        server.last_speech_backend = None
        if selected == "auto" and not stopping():
            backend = "cpu"
            take, status = render(backend)
            fallback = status == 200
    return take, status, backend, fallback


def speech_preview(handler, setup, text, backend, check=None, reference=None, batch=None):
    server = handler.server
    result, status, _, fallback = render_with_device(server, backend,
        lambda device: render_preview(server, setup, text, device, check, reference, batch),
        lambda: server.retiring.is_set())
    if fallback:
        result["cpu_fallback"] = True
    return handler.json(result, status)


def render_preview(server, setup, text, backend, check=None, reference=None, batch=None):
    from ..native.runtime import render_selected
    try:
        effect = "none"
        quick_take = isinstance(reference, dict) and "effect" in reference
        if quick_take:
            reference = reference.copy()
            effect = reference.pop("effect")
            if not check or effect not in ("none", "phone", "radio"):
                raise ValueError("invalid_reference")
        result = render_selected(setup, text, backend=backend, **({"reference":reference} if reference is not None else {}))
    except (OSError, ValueError, RuntimeError) as exc:
        code = str(exc)
        return ({"error": code if code in {
            "invalid_reference", "unknown_drama_model", "drama_model_pin_mismatch", "cmake_required",
            "native_build_failed", "native_model_or_codec_error", "native_render_timeout",
            "invalid_spoken_text", "model_changed", "model_not_ready",
            "vulkan_unavailable", "unsupported_speech_backend", "upstream_hash_mismatch", "speech_runtime_changed"} else "preview_unavailable"}, 409)
    if check and not check():
        return ({"error":"stale"},409)
    if check or batch is not None:
        import base64
        import hashlib
        from ..core.wav_mark import mark_wav
        raw = base64.b64decode(result["audio"],validate=True)
        if (quick_take and reference.get("scene") and reference.get("pcm")
                and not result.get("reached_limit")):
            from ..native.runtime import fit_dialogue_pause
            raw = fit_dialogue_pause(raw, reference, result.get("tempo", 1.0))
        settings = dict(workflow="take",workflow_version=1,models=["fish-drama3-native"],
            backend=result["backend"],engine=result["engine"],variant=result["variant"],
            model_sha256=result["model_sha256"],sample_rate=result["rate"],frame_budget=result["frame_budget"])
        marked = mark_wav(raw,settings)
        if effect != "none":
            from .quick_audio import effect_take
            # Cache the final performance after timing edits, before the channel effect.
            result = {**result,"clean_take":marked}
            marked = effect_take(marked,effect)
        result = {**result,"audio":base64.b64encode(marked).decode("ascii"),
                  "audio_sha256":hashlib.sha256(marked).hexdigest()}
    if batch is not None and not result.get("reached_limit"):
        from pathlib import Path
        from ..core.model_setup import _local_path
        from ..core.provenance import hash_file
        import os
        import tempfile
        try:
            root = Path(_local_path(str(server.disc.output / "Takes"), destination=True))
            root.mkdir(parents=True, exist_ok=True)
            name = batch+"-"+result["audio_sha256"]+".wav"
            dest = root / name
            with tempfile.NamedTemporaryFile(dir=root,delete=False) as f:
                temp = Path(f.name)
                f.write(marked)
                f.flush()
                os.fsync(f.fileno())
            try:
                try:
                    os.link(temp,dest)
                except FileExistsError:
                    if dest.is_symlink() or hash_file(dest)!=result["audio_sha256"]:
                        raise ValueError("changed")
            finally:
                temp.unlink(missing_ok=True)
            result["saved_take"] = name
        except (OSError,ValueError):
            return ({"error":"storage_error"},409)
    if server is not None and backend in ("cpu", "vulkan") and result.get("audio") and result.get("samples"):
        server.last_speech_backend = backend
    return result, 200


def _line_preview(handler, ws, data):
    setup = handler.server.model_setup
    if not setup or setup.read_only or handler.server.device:
        return handler.json({"error":"read_only"},403)
    if (set(data)-{"reference"} != {"action","revision","id","text","backend"} or
            not all(isinstance(value,str) for key,value in data.items() if key!="reference") or
            data["backend"] not in ("cpu","vulkan") or not 1 <= len(data["text"]) <= 400):
        return handler.json({"error":"invalid_body"},400)
    def current():
        with project_lock(ws.root,"web-line-preview",write_status=False,thread_wait=_EDITOR_WAIT):
            if (handler.server.workspaces.get(ws.id) is not ws or handler.server.retiring.is_set()
                    or not job.status(ws.root)["source_fresh"] or job.export_revision(ws.root) != data["revision"]):
                return False
            line = read_state(ws.root,"translations")["translations"].get(data["id"])
            if not line or line["text"] != data["text"]:
                return False
            row = next((r for r in job.rows(ws.root) if r["id"] == data["id"]),None)
            return bool(row and not row.get("tokens"))
    if not current():
        return handler.json({"error":"stale"},409)
    return speech_preview(handler, setup, data["text"], data["backend"], current, data.get("reference"))


def handle(handler, ws, data):
    if (ws.read_only or ws.kind != "project" or hasattr(ws, "sandbox_names")
            or handler.server.retiring.is_set() or not text_config(ws.root)):
        return handler.json({"error":"read_only"},403)
    root = ws.root
    try:
        from ..core.address_policy import policy,update
        if data.get("action") == "draft_review":
            ids = data.get("ids")
            if (not isinstance(ids,list) or not 1 <= len(ids) <= 128 or
                    not all(isinstance(k,str) and k for k in ids) or len(set(ids)) != len(ids)):
                return handler.json({"error":"invalid_body"},400)
            with project_lock(root,"web-text-list",write_status=False,thread_wait=_EDITOR_WAIT):
                if not job.status(root)["source_fresh"]:
                    return handler.json({"error":"stale"},409)
                values = read_state(root,"translations")["translations"]
                wanted = set(ids)
                projects = getattr(handler.server,"browser_projects",None)
                protected = getattr(projects,"unchanged_targets",{}).get(ws.id,())
                items = [dict(id=r["id"],source=r["source"],text=values.get(r["id"],{}).get("text",""))
                         for r in read_state(root,"inventory")["entries"]
                         if r["id"] in wanted and r["id"] not in protected]
                return handler.json({"items":items, "revision":job.export_revision(root)})
        if data.get("action") == "speech_preview":
            return _line_preview(handler, ws, data)
        if data.get("action") == "subtitle_drafts":
            projects = getattr(handler.server, "browser_projects", None)
            protected = getattr(projects, "unchanged_targets", {}).get(ws.id, ())
            if (not ws.start or ws.start.get("medium") not in ("film","episode","game")
                    or not isinstance(data.get("ids"), list)
                    or any(not isinstance(k,str) or k in protected for k in data["ids"])):
                return handler.json({"error":"invalid_body"},400)
        if data.get("action") in ("local_draft", "subtitle_drafts"):
            return _local_draft(handler, root, data)
        if data.get("action")=="address":
            if job.config(root)["target_locale"].lower().split("-")[0]!="de" or not any(r["id"]==data["id"] for r in job.rows(root)):
                raise ValueError
            update(root,data["id"],data)
            return handler.json({"ok":True})
        if data.get("action") == "page":
            offset, query = data.get("offset"), data.get("query")
            if type(offset) is not int or offset < 0 or not isinstance(query,str) or len(query)>200:
                return handler.json({"error":"invalid_body"},400)
            from .dubforge_import import RECORDING_FILTERS, enrich, recording_view
            group = data.get("voice_filter", "")
            if group != "" and (group not in RECORDING_FILTERS or data.get("focus") is not None):
                return handler.json({"error":"invalid_body"},400)
            view = recording_view(getattr(handler.server, "browser_projects", None), ws)
            if group and (not view or "groups" not in view):
                return handler.json({"error":"text_unavailable"},409)
            with project_lock(root,"web-text-list",write_status=False,thread_wait=_EDITOR_WAIT):
                values = read_state(root,"translations")["translations"]
                rows = read_state(root,"inventory")["entries"]
                projects = getattr(handler.server, "browser_projects", None)
                collection = getattr(projects, "import_formats", {}).get(ws.id) == "collection"
                # Only a paired file can have missing translations. A collection can
                # also contain source-only files. Determine this before filtering.
                def part(row):
                    return row["id"].partition("/")[0] if collection else ""

                paired = {part(r) for r in rows if r.get("reference") is not None}
                focus = data.get("focus")
                if focus is not None:
                    if not isinstance(focus,str) or query:
                        return handler.json({"error":"invalid_body"},400)
                    index = next((i for i,row in enumerate(rows) if row["id"]==focus), None)
                    if index is None:
                        return handler.json({"error":"stale"},409)
                    offset = (index//20)*20
                if group:
                    members = view["groups"][group]
                    rows = [r for r in rows if r["id"] in members]
                if query:
                    term = query.casefold()
                    rows = [r for r in rows if any(term in s.casefold() for s in (
                        r["id"],r["source"],r.get("reference") or "",values.get(r["id"],{}).get("text","")))]
                if offset>=len(rows):
                    offset = (max(0,len(rows)-1)//20)*20
                items = [dict(id=r["id"], source=r["source"], text=values.get(r["id"],{}).get("text",""))
                         for r in rows[offset:offset+20]]
                prefixes = getattr(projects, "inline_parts", {}).get(ws.id, ()) if projects else ()
                unchanged = getattr(projects, "unchanged_targets", {}).get(ws.id, ())
                for item, row in zip(items, rows[offset:offset+20]):
                    if row.get("tokens"):
                        item["has_tokens"] = True
                    if item["id"] in unchanged:
                        item["preserve_target"] = True
                    if prefixes and item["id"].startswith(prefixes):
                        from said.text.xliff_inline import codes
                        item["xliff_codes"] = codes(item["source"])
                    if part(row) in paired:
                        item["reference"] = row.get("reference") or ""
                if "voice_cues" in (getattr(ws,"media",None) or {}):
                    import json as cue_json
                    from .progress import media_payload
                    visible = {item["id"]:item for item in items}
                    for cue in cue_json.loads(media_payload(ws)):
                        if cue["id"] in visible:
                            visible[cue["id"]]["interval"] = {
                                "start_ms":cue["start_ms"], "end_ms":cue["end_ms"],
                                "speaker":cue.get("speaker"), "manual":cue["id"].startswith("voice/"),
                                "estimated":cue["id"].startswith("asr/")}
                choices = job.entry_choices(root, [r["id"] for r in items])
                for item in items:
                    if item["id"] in choices:
                        item["choice"] = choices[item["id"]]
                page = dict(items=items,offset=offset,total=len(rows),revision=job.export_revision(root))
                language = _draft_language(root)
                if language:
                    from .print_workspace import _translation_path
                    from ..text.print_translation import MAX_PARAGRAPH
                    available = bool(_translation_path())
                    if not available:
                        page["translation_setup"] = True
                    from .project_external import CUES, GAME_TEXT
                    fmt = getattr(projects, "import_formats", {}).get(ws.id)
                    medium = (getattr(ws, "start", None) or {}).get("medium")
                    if medium in ("film", "episode") or (medium == "game" and (
                            getattr(ws, "media", None) or fmt in CUES or fmt in GAME_TEXT)):
                        if available:
                            page["game_text_language" if medium == "game" and fmt in GAME_TEXT
                             else "subtitle_language"] = language
                        issues = {}
                        proposals = _suggestions(root, items, issues=issues)
                        for item in items:
                            if not item["text"] and not item.get("reference") and item["id"] in proposals:
                                item["suggestion"] = proposals[item["id"]]
                            elif item["id"] in issues:
                                item["draft_issue"] = issues[item["id"]]
                    if available:
                        for item, row in zip(items, rows[offset:offset+20]):
                            if (not row.get("tokens") and row["source"].strip()
                                    and len(row["source"]) <= MAX_PARAGRAPH and not item.get("preserve_target")):
                                item["local_draft"] = language
                            elif (page.get("subtitle_language") or page.get("game_text_language")) and len(row["source"]) > MAX_PARAGRAPH:
                                item["draft_issue"] = "too_long"
                if (root / bible.STATE).is_file():
                    page["bible"] = True
                    bound = {item["id"] for item in items if values.get(item["id"], {}).get("context_consumptions")}
                    if bound:
                        try:
                            bible.require_current_context_locked(root, bound)
                        except bible.ContextReviewRequired as exc:
                            bound.difference_update(exc.units)
                    for item in items:
                        item["reviewed"] = item["id"] in bound
            # Inspect only the visible page, outside the project lock. Never grade the draft.
            for item in items:
                if "reference" in item:
                    if item.get("text") and item["reference"]:
                        flags = job.retranslation_flags(item["source"], item["text"], item["reference"])
                        if flags:
                            item["revision_flags"] = flags
                    issues = inspect_line(item["source"], item["reference"])
                    if issues:
                        item["reference_issues"] = issues
            if job.config(root)["target_locale"].lower().split("-")[0]=="de":
                address=policy(root)[0]
                for item in items:
                    item["address"]={**address,"lines":{item["id"]:address["lines"].get(item["id"])}}
            enrich(view, page)
            from .project_external import page_notes
            page_notes(getattr(handler.server, "browser_projects", None), ws, page)
            return handler.json(page)
        if (set(data)-{"context","choice"}!={"action","id","text","revision"} or data["action"] not in ("preview","save")
                or not isinstance(data["id"],str) or not isinstance(data["text"],str)
                or not data["text"].strip() or len(data["text"])>16000):
            return handler.json({"error":"invalid_body"},400)
        with project_lock(root,"web-text",write_status=False,thread_wait=_EDITOR_WAIT):
            if job.export_revision(root)!=data["revision"]:
                return handler.json({"error":"stale"},409)
            projects = getattr(handler.server, "browser_projects", None)
            prefixes = getattr(projects, "inline_parts", {}).get(ws.id, ()) if projects else ()
            preserve = data["id"] in getattr(projects, "unchanged_targets", {}).get(ws.id, ())
            inline = prefixes and data["id"].startswith(prefixes)
            if preserve or inline:
                row = next((r for r in read_state(root, "inventory")["entries"] if r["id"] == data["id"]), None)
                if row is None:
                    return handler.json({"error":"stale"},409)
                if preserve and data["text"] != row.get("reference"):
                    return handler.json({"error":"validation","errors":["xliff_unchanged"]},422)
            if inline:
                from said.text.xliff_inline import check_wording
                try:
                    check_wording(row["source"], data["text"])
                except ValueError:
                    return handler.json({"error":"validation","errors":["xliff_placeholders"]},422)
            decision = None
            if "choice" in data:
                value, result, decision = job.preview_entry(root, data["id"], data["text"], data["choice"])
            else:
                value, result = job.preview_candidate(root,data["id"],data["text"])
            if not result["ok"]:
                return handler.json({"error":"validation","errors":result["errors"]},422)
            saved = data["action"]=="save"
            context = None
            receipts = None
            if result.get("bible"):
                packet = bible.resolve_units(root, [data["id"]])[data["id"]]
                review = bible.ManualReview.for_candidate(packet, value)
                if saved and data.get("context") != review.sha256:
                    return handler.json({"error":"stale"},409)
                receipts = {data["id"]: review}
                current = False
                if not saved and data["text"] == value and (
                    read_state(root, "translations")["translations"].get(data["id"], {}).get("text") == value
                ):
                    try:
                        bible.require_current_context_locked(root, [data["id"]])
                        current = True
                    except bible.ContextReviewRequired:
                        pass
                context = {"token": review.sha256, "work": packet["query"]["work"], "current": current,
                           "edition": packet["query"]["edition"], "revision": packet["revision"],
                           "partial": not packet["query"]["mapping_complete"],
                           "uncertain": len(packet["uncertain"]),
                           "rules": [d["check"]["value"] for d in packet["decisions"]]}
                if not saved:
                    from .bible_labels import preview_notes
                    source = next((r["source"] for r in read_state(root, "inventory")["entries"]
                                   if r["id"] == data["id"]), None)
                    guidance = preview_notes(packet, value, job.config(root)["target_locale"], source)
                    if guidance["issues"] or guidance["notes"] or guidance.get("delivery"):
                        context["guidance"] = guidance
            elif "context" in data:
                return handler.json({"error":"stale"},409)
            if saved:
                if decision is not None:
                    job.answer(root, decision, value, {"kind": "entry", "ids": [data["id"]]}, "webui")
                receipt = job.accept(root,{data["id"]:data["text"]},author="webui",context_receipts=receipts)
                if receipt["rejected"]:
                    return handler.json({"error":"validation"},422)
            reply = dict(text=value,revision=job.export_revision(root),warnings=result.get("warnings",[]))
            if decision is not None and saved:
                reply["choice"] = job.entry_choices(root, [data["id"]])[data["id"]]
            if context and not saved:
                reply["context"] = context
        if saved:
            handler.server.events.publish(ws.id,"receipt.changed","webui")
        return handler.json(reply)
    except JobLockedError:
        return handler.json({"error":"locked"},409)
    except job.TextJobError as exc:
        return handler.json({"error":"stale" if exc.kind=="stale" else "validation"},422)
    except (OSError,ValueError,RuntimeError,KeyError):
        return handler.json({"error":"text_unavailable"},409)
