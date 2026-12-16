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


def _draft_language(root):
    from ..text.print_translation import source_key
    config = job.config(root)
    if config["target_locale"].lower().split("-")[0] == "de":
        return source_key(config["source_locale"])


def _local_draft(handler, root, data):
    from . import print_workspace as mt
    from ..text.print_translation import MAX_PARAGRAPH, REVISION, SOURCES
    if (set(data) != {"action", "id", "revision", "noncommercial"}
            or data["noncommercial"] is not True or not isinstance(data["id"], str)):
        return handler.json({"error":"invalid_body"},400)
    with project_lock(root,"web-text-draft",write_status=False,thread_wait=_EDITOR_WAIT):
        revision = job.export_revision(root)
        if revision != data["revision"]:
            return handler.json({"error":"stale"},409)
        language = _draft_language(root)
        row = next((r for r in job.rows(root) if r["id"] == data["id"]), None)
        if (not language or not row or row.get("tokens") or not row["source"].strip()
                or len(row["source"]) > MAX_PARAGRAPH):
            return handler.json({"error":"unsupported_line"},422)
        source = row["source"].strip()
    if not mt._gate.acquire(False):
        return handler.json({"error":"busy"},429)
    try:
        from ..core import diagnostics
        with diagnostics.job("translate") as run:
            run.step("translate")
            value = mt._local_translation(getattr(handler.server, "browser_projects", None) or handler.server,
                data, lambda model: model.translate([source], source_language=SOURCES[language],
                                                    target_language="deu_Latn")[source])
    except mt.TranslationUnavailable:
        return handler.json({"error":"translation_unavailable"},422)
    finally:
        mt._gate.release()
    with project_lock(root,"web-text-draft",write_status=False,thread_wait=_EDITOR_WAIT):
        if revision != job.export_revision(root) or language != _draft_language(root):
            return handler.json({"error":"stale"},409)
    return handler.json({"id":row["id"], "revision":revision, "model_revision":REVISION,
                         "draft":value, "language":language})


def handle(handler, ws, data):
    if (ws.read_only or ws.kind != "project" or hasattr(ws, "sandbox_names")
            or handler.server.retiring.is_set() or not text_config(ws.root)):
        return handler.json({"error":"read_only"},403)
    root = ws.root
    try:
        from ..core.address_policy import policy,update
        if data.get("action") == "local_draft":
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
                    if item["id"] in unchanged:
                        item["preserve_target"] = True
                    if prefixes and item["id"].startswith(prefixes):
                        from said.text.xliff_inline import codes
                        item["xliff_codes"] = codes(item["source"])
                    if part(row) in paired:
                        item["reference"] = row.get("reference") or ""
                choices = job.entry_choices(root, [r["id"] for r in items])
                for item in items:
                    if item["id"] in choices:
                        item["choice"] = choices[item["id"]]
                page = dict(items=items,offset=offset,total=len(rows),revision=job.export_revision(root))
                language = _draft_language(root)
                if language:
                    from .print_workspace import _translation_path
                    from ..text.print_translation import MAX_PARAGRAPH
                    if _translation_path():
                        for item, row in zip(items, rows[offset:offset+20]):
                            if (not row.get("tokens") and row["source"].strip()
                                    and len(row["source"]) <= MAX_PARAGRAPH and not item.get("preserve_target")):
                                item["local_draft"] = language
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
