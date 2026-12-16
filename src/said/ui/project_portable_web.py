"""Authenticated POST only, dispatched after server.Handler's session and body guards."""
import base64
from contextlib import ExitStack
import re
import secrets
import stat
from time import monotonic

from . import project_portable as portable
from .project_storage import _directory, _folders
from .workspaces import document

# 245760 base64 characters leave over 16 KiB for the existing JSON envelope.
LIMIT = 180 * 1024
BINARY_LIMIT = portable._MAX
_TTL = 300


class _Conflict(ValueError):
    pass


class _Refused(ValueError):
    pass


def _check(condition):
    if not condition:
        raise _Refused()


def _available(server, projects):
    _check(projects is not None and server.browser_projects is projects
           and not projects.read_only and not server.retiring.is_set()
           and projects.workspaces is server.workspaces)
    registered = list(server.workspaces.values())
    _check(not registered or not all(hasattr(ws, "sandbox_names") for ws in registered))


def _regular(ws):
    return (ws.kind == "project" and not ws.read_only and not hasattr(ws, "sandbox_names")
            and ws.start and not ws.media and not ws.disc and not ws.scene_register)


def _identity(root):
    st = _directory(root)
    return st.st_dev, st.st_ino


def _scope(server, projects, key):
    ws = server.workspaces.get(key) if isinstance(key, str) else None
    _check(ws and _regular(ws))
    root = _folders(server, ws).get("project")
    _check(root and root not in projects.originals and not ws.start.get("evidence") and not ws.start.get("game"))
    identity = _identity(root)
    record = document(root, "start.json")
    _check(record.get("layout") == "locale-v1" and record.get("selection") == ws.start
           and not {"disc", "external", "media"} & record.keys())
    targets = record.get("targets", [record.get("target")])
    _check(isinstance(targets, list) and 1 <= len(targets) <= 32)
    expected = [projects._job_root(root, i, record) for i in range(len(targets))]
    group = [item for item in list(server.workspaces.values()) if item.root.parent == root]
    by_root = {item.root: item.id for item in group}
    _check(len(group) == len(expected) == len(set(expected)) and by_root.keys() == set(expected))
    for item in group:
        _check(server.workspaces.get(item.id) is item and _regular(item) and item.start == ws.start
               and _folders(server, item).get("project") == root)
    # A moved parent can retain all job identities. Capture the start receipt
    # too: its local import binding is deliberately absent from the backup.
    return root, tuple(by_root[path] for path in expected), identity, record


def _destination(projects):
    locations = getattr(projects,"locations",None)
    root = locations.checked(locations.default) if locations else projects.root
    parent = _identity(root.parent)
    try:
        current = _identity(root)
    except FileNotFoundError:
        current = None
    return (root, *parent, current)


def _coverage(item):
    """Report only validated, packaged state. No filenames or user text."""
    states = item["state"]
    result = {"locale": item["locale"], "plans": len(item["plans"]),
              "answers": len(states["answers"]["answers"])}
    for section, field, label in (("bible", "revisions", "bible_revisions"),
                                  ("queries", "queries", "context_queries"),
                                  ("rejected", "attempts", "rejected_attempts")):
        if section in states:
            result[label] = len(states[section][field])
    receipt = states["translations"]
    if "review_history" in receipt:
        history = receipt["review_history"]
        result["review_entries"] = (len(history) if isinstance(history, list)
                                    and all(isinstance(row, dict) for row in history) else None)
    return result


def _retention(item):
    state = item["state"]
    texts = state["translations"]["translations"]
    # Records, not distinct decisions or proof of a current approval.
    return {"locale": item["locale"],
            "texts_with_context": sum(bool(row.get("context_consumptions")) for row in texts.values()),
            "bible_decision_records": sum(isinstance(row.get("bible"), dict)
                                          for row in state["answers"]["answers"])}


def _separate_files(root):
    # Reuse the inbox owner's paths. Never open a ledger or inspect attachments.
    from .inbox import ANSWERS, REQUESTS, SIGHT
    for kind, relative in (("inbox_requests", REQUESTS), ("speaker_questions", SIGHT),
                           ("speaker_answers", ANSWERS)):
        path = root / relative
        try:
            _directory(path.parent)
            info = path.lstat()
        except FileNotFoundError:
            continue
        except (ValueError, OSError):
            yield kind, "unknown"
            continue
        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
            yield kind, "unknown"
        elif info.st_size:
            yield kind, "nonempty_file"


def _speaker_counts(questions, answers, inbox):
    """Count only. Never resolve a reference or promote an answer to a decision."""
    issues = set()
    rows = [] if questions is None else questions.get("questions")
    records = {} if answers is None else answers.get("answers")
    if not isinstance(rows, list) or not isinstance(records, dict):
        raise ValueError("Invalid speaker inventory")
    if answers is not None and answers.get("schema") != inbox.source_fields()["speaker_answer_schema"]:
        issues.add("answer_schema_unknown")
    targets = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid speaker question")
        key = inbox.identifier(row.get("id"))
        if key in targets:
            issues.add("duplicate_question")
        targets.add(key)
        if row.get("frames") or row.get("original_audio"):
            issues.add("media_not_checked")
    holds = suggestions = 0
    for key, answer in records.items():
        inbox.identifier(key)
        if not isinstance(answer, dict):
            raise ValueError("Invalid speaker answer")
        review = answer.get("review")
        if review is None:
            issues.add("review_missing")
        elif (not isinstance(review, dict) or review.get("target") != key
              or review.get("choice") not in ("hold", "confirm")):
            issues.add("review_mismatch")
            continue
        elif review["choice"] == "hold":
            holds += 1
            continue
        if inbox._cluster_suggestion(answer):
            suggestions += 1
        try:
            inbox.canonical_role(answer.get("role"))
            inbox.confidence(answer.get("confidence"))
        except (ValueError, TypeError, OverflowError):
            issues.add("role_or_confidence_invalid")
    if records.keys() - targets:
        issues.add("answers_without_local_question")
    if targets - records.keys():
        issues.add("questions_without_local_answer")
    if rows or records or (answers and answers.get("review_history")):
        issues.add("original_binding_unverified")
    return {"questions": len(rows), "answers": len(records), "holds": holds,
            "suggestions": suggestions}, issues


def _preview_stamp(server, key, scope, pin):
    return portable._hash(portable._encode(
        ["said.portable.preview.v2", server.identity, key, scope[1:], pin]))


def _speaker_target(server, workspace, scope, root, preview):
    """Match the selected job to this session's prepare response before reading evidence."""
    _, ordered, _, record = scope
    targets = record.get("targets", [record.get("target")])
    locale = preview["locale"]
    _check(isinstance(locale, str) and len(locale) <= 40 and targets.count(locale) == 1
           and ordered.count(workspace) == 1 and ordered[targets.index(locale)] == workspace
           and root.name == "job-" + locale)
    for field in ("sha256", "stamp"):
        _check(isinstance(preview[field], str) and re.fullmatch("[0-9a-f]{64}", preview[field]))
    stamp = _preview_stamp(server, workspace, scope, preview["sha256"])
    _check(secrets.compare_digest(stamp, preview["stamp"]))
    return locale


def inspect_speaker_state(server, workspace, *, preview=None):
    """Explicit local inspection of one registered project job, outside projects.lock.

    Counts never assert resolution, consent or portability.
    Do not call Inbox.card here: it opens original media and evidence.
    """
    from . import inbox
    projects = server.browser_projects
    result = {"transferable": False, "counts": None}
    try:
        _available(server, projects)
        with projects.lock, ExitStack() as locks:
            _available(server, projects)
            scope = _scope(server, projects, workspace)
            ws = server.workspaces[workspace]
            root = ws.root
            if preview is not None:
                locale = _speaker_target(server, workspace, scope, root, preview)
            api = portable._contracts()
            reader = portable._Reader(api)
            if getattr(api, "guard", None):
                with portable._stage("changed"):
                    reader.read(root / api.guard, optional=True, guard_stack=locks)
            if preview is not None:
                config = reader.read(root / api.paths["config"])
                _check(config.get("schema") == api.schemas["config"]
                       and config.get("target_locale") == locale)
            questions = reader.read(root / inbox.SIGHT, optional=True)
            answers = reader.read(root / inbox.ANSWERS, optional=True)
            counts, issues = _speaker_counts(questions, answers, inbox)
            if "inbox_requests" in dict(_separate_files(root)):
                issues.add("request_log_not_checked")
            with portable._stage("changed"):
                reader.verify()
                _available(server, projects)
                _check(server.workspaces.get(workspace) is ws and ws.root == root
                       and _scope(server, projects, workspace) == scope)
    except _Refused:
        return {**result, "reasons": ["workspace_unavailable"]}
    except portable._PROJECT_ERRORS + (OverflowError,) as exc:
        reason = getattr(exc, "portable_reason", None)
        return {**result, "reasons": [reason if reason in ("changed", "location", "limit")
                                      else "invalid_or_unreadable"]}
    if preview is not None:
        result["locale"] = locale
    return {**result, "counts": counts, "reasons": sorted(issues) or ["no_local_records"]}


def _metadata(blob, pin):
    # No packaged IDs, folder paths or external bindings are accepted as UI authority.
    payload = portable._decode(blob, pin, portable._contracts())
    selection = payload["selection"]
    _check(not selection["game"] and not selection["evidence"])
    source = portable._source(payload["source"])
    for value in (selection, payload["versions"], source):
        _check(not re.search(r"(?<![\w.-])/", portable._encode(value).decode()))
    return {"title": selection["work"], "edition": selection["edition"],
            "medium": selection["medium"], "season": selection["season"],
            "episode": selection["episode"], "source": payload["source_locale"],
            "retention": {"schema": "said.ui.portable.retention.v1",
                          "excluded": ["inbox_requests", "speaker_questions", "speaker_answers",
                                       "dialogue_drafts", "bible_drafts", "tab_search_state",
                                       "workspace_links"],
                          "requires_empty": ["text_questions"],
                          "may_include": ["saved_notes", "reviewer_names"],
                          "rebuilt": ["dialogue_search", "bible_search"],
                          "languages": [_retention(v) for v in payload["versions"]]},
            "coverage": {"schema": "said.ui.portable.coverage.v1", "bytes": len(blob),
                         "source_units": len(source),
                         "languages": [_coverage(v) for v in payload["versions"]]},
            "versions": [{"locale": v["locale"],
                          "count": len(v["state"]["translations"]["translations"])}
                         for v in payload["versions"]]}


def _register(server, projects, root, summary):
    record = document(root, "start.json")
    targets = [row["locale"] for row in summary["versions"]]
    _check(record.get("targets", [record.get("target")]) == targets
           and record.get("target") == targets[0] and record.get("layout") == "locale-v1"
           and record.get("selection") == dict(work=summary["title"], edition=summary["edition"],
                   medium=summary["medium"], season=summary["season"], episode=summary["episode"],
                   game="", evidence=""))
    created = {}
    for index, target in enumerate(targets):
        ws = projects._workspace(root, record, index)
        _check(ws.id not in server.workspaces and ws.id not in created and _regular(ws)
               and ws.start == record["selection"] and ws.root == projects._job_root(root, index, record)
               and ws.root.parent == root)
        metadata = ws.metadata()
        _check(metadata["target_locale"] == target)
        if "import_id" in record or "source_locale" in metadata:
            _check(metadata.get("source_locale") == summary["source"])
        created[ws.id] = ws
    _available(server, projects)
    _check(not created.keys() & server.workspaces.keys())
    server.workspaces.update(created)
    return {"workspace": next(iter(created)), "workspaces": list(created)}


def _operation(pin, code=None):
    if code is None:
        return portable._hash(b"said.portable.restore.v1:" + pin.encode("ascii"))[:32]
    _check(isinstance(code, str) and re.fullmatch("[0-9a-f]{32}", code))
    return portable._hash(b"said.portable.copy.v1:" + (pin + ":" + code).encode("ascii"))[:32]


def _reopen(server, projects, binding, operation, blob, pin, summary, preview_root):
    # BrowserProjects reserves ambiguous and incomplete receipts as (None, None).
    digest, key = binding
    if key not in server.workspaces:
        raise _Conflict()
    scope = _scope(server, projects, key)
    root, ordered, identity, record = scope
    if preview_root != (root, identity):
        raise _Conflict()
    legacy = operation == _operation(pin) and digest == pin
    if not legacy and digest != portable._restore_digest(root, operation, pin):
        raise _Conflict()
    targets = [row["locale"] for row in summary["versions"]]
    if (record.get("import_id") != operation or record.get("import_sha256") != digest
            or record.get("target") != targets[0]
            or record.get("targets", [record.get("target")]) != targets):
        raise _Conflict()
    api = portable._contracts()
    expected = portable._decode(blob, pin, api, standalone=True)
    with ExitStack() as locks:
        if portable._snapshot(root, api, locks=locks) != expected:
            raise _Conflict()
        _available(server, projects)
        if (ordered[0] != key or _scope(server, projects, key) != scope
                or projects.imports.get(operation) != binding):
            raise _Conflict()
        return {"workspace": key, "workspaces": list(ordered), "reopened": True}


def _binary_size(size):
    if size > BINARY_LIMIT:
        raise OverflowError()
    _check(size > 0)


def _dispatch(server, projects, data, *, upload=None):
    _available(server, projects)
    action = data.get("action")
    if action in ("prepare", "download"):
        _check(upload is None)
        fields = {"action", "workspace"}
        if "guidance" in data:
            _check(action == "prepare" and data["guidance"] in ("de", "en"))
            fields.add("guidance")
        binary = "binary" in data
        if binary:
            _check(action == "download" and data["binary"] is True)
            fields.add("binary")
        _check(set(data) == fields or (action == "download" and set(data) == fields | {"stamp"}))
        if "stamp" in data:
            _check(isinstance(data["stamp"], str) and re.fullmatch("[0-9a-f]{64}", data["stamp"]))
        scope = _scope(server, projects, data["workspace"])
        try:
            blob, pin = portable.backup(scope[0])
        except portable._PROJECT_ERRORS as exc:
            if "guidance" in data:
                # The same failed snapshot supplies the diagnostic. Never read a second version.
                exc.backup_guidance = portable.backup_problem(exc, locale=data["guidance"])["next_steps"]
            raise
        if binary or action == "prepare":
            _binary_size(len(blob))
        elif len(blob) > LIMIT:
            raise OverflowError()
        summary = _metadata(blob, pin)
        if action == "prepare":
            # Advisory snapshot only. Package files do not attest to the
            # presence, absence or resolution of local inbox cards.
            for row, key in zip(summary["retention"]["languages"], scope[1], strict=True):
                warnings = dict(_separate_files(server.workspaces[key].root))
                if warnings:
                    row["separate_files"] = warnings
        _available(server, projects)
        _check(scope == _scope(server, projects, data["workspace"]))
        # A digest alone cannot distinguish independent copies of identical text.
        if action == "prepare" or "stamp" in data:
            stamp = _preview_stamp(server, data["workspace"], scope, pin)
            if action == "prepare":
                return {"stamp": stamp, "members": sorted(scope[1]), "sha256": pin, "summary": summary}
            if not secrets.compare_digest(stamp, data["stamp"]):
                raise _Conflict()
        if binary:
            return blob, pin
        return {"content": base64.b64encode(blob).decode("ascii"), "sha256": pin,
                "summary": summary}
    fields = {"action", "sha256"}
    if upload is None:
        fields.add("content")
    if action == "preview":
        _check(set(data) in (fields, fields | {"independent"}, fields | {"resume_code"}))
        _check("independent" not in data or data["independent"] is True)
    else:
        fields.add("ticket")
        _check(action == "restore" and set(data) in (fields, fields | {"resume_code"}))
    _check("resume_code" not in data or isinstance(data["resume_code"], str))
    pin = data["sha256"]
    _check(isinstance(pin, str) and re.fullmatch("[0-9a-f]{64}", pin))
    if upload is not None:
        _check(type(upload) is bytes)
        _binary_size(len(upload))
        blob = upload
    else:
        content = data["content"]
        _check(isinstance(content, str))
        if len(content) > 4 * (LIMIT // 3):
            raise OverflowError()
        blob = base64.b64decode(content, validate=True)
        _check(base64.b64encode(blob).decode("ascii") == content)
    summary = _metadata(blob, pin)
    destination = _destination(projects)
    _available(server, projects)
    now = monotonic()
    tickets = getattr(projects, "_portable_tickets", {})
    tickets = projects._portable_tickets = {k: v for k, v in tickets.items() if now < v[0]}
    imports = getattr(projects, "imports", {})
    if action == "preview":
        fresh_copy = data.get("independent", False)
        code = secrets.token_hex(16) if fresh_copy else data.get("resume_code")
        operation = _operation(pin, code)
        previous = imports.get(operation)
        if fresh_copy and (operation in imports or operation == _operation(pin)
                           or any(entry[5] == operation for entry in tickets.values())):
            raise _Conflict()
        if "resume_code" in data and previous is None:
            raise _Conflict()
        preview_root = None
        if previous is not None:
            ws = server.workspaces.get(previous[1])
            if ws and _regular(ws) and ws.root.parent.parent in getattr(projects, "library_roots", (projects.root,)):
                preview_root = (ws.root.parent, _identity(ws.root.parent))
        token = secrets.token_hex(24)
        if token in tickets:
            raise _Conflict()
        if len(tickets) >= 16:
            tickets.pop(next(iter(tickets)))
        tickets[token] = (now + _TTL, server.identity, pin, destination, previous, operation, preview_root)
        return {"ticket": token, "summary": summary, "existing": previous is not None,
                **({"resume_code": code} if fresh_copy else {})}
    ticket = data["ticket"]
    _check(isinstance(ticket, str) and re.fullmatch("[0-9a-f]{48}", ticket))
    binding = tickets.pop(ticket, None)
    _check(binding and binding[1:4] == (server.identity, pin, destination))
    operation = binding[5]
    _check(operation == _operation(pin, data.get("resume_code")))
    previous = imports.get(operation)
    if binding[4] != previous:
        raise _Conflict()
    if previous is not None:
        try:
            return _reopen(server, projects, previous, operation, blob, pin, summary, binding[6])
        except _Refused:
            raise
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
            if getattr(exc, "portable_reason", None) == "changed":
                raise
            raise _Conflict() from exc
    if destination[-1] is None:
        destination[0].mkdir(mode=0o700, exist_ok=False)
    fresh = _destination(projects)
    _check(fresh[:3] == destination[:3] and fresh[-1] is not None
           and (destination[-1] is None or fresh == destination))
    _available(server, projects)
    try:
        request = portable._RestoreRequest(fresh[0], pin, operation)
        root = portable.restore(fresh[0], blob, pin, request)
    except portable.PublicationUncertain:
        projects.imports = imports
        imports[operation] = (None, None)
        raise _Conflict() from None
    projects.imports = imports
    imports[operation] = (None, None)
    # start.json has now been published. Never encourage a blind second restore.
    try:
        result = _register(server, projects, root, summary)
        imports[operation] = (portable._restore_digest(root, operation, pin), result["workspace"])
        return result
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, RecursionError):
        return {"restart_required": True}


def read_binary(handler, size):
    """Authenticated frame from the portable route. The JSON body limit is independent."""
    if size is None or size > BINARY_LIMIT:
        handler.json({"error": "portable_size"}, 413)
        handler.discard_rejected_body(size)
        return
    header = handler.one_header("X-SAID-Portable")
    try:
        if not (size and handler.one_header("Content-Type") and header
                and len(header) <= 1024 and header.isascii() and header.isprintable()):
            raise ValueError
        data = portable._json(header)
        if (not isinstance(data, dict) or data.get("action") not in ("preview", "restore")
                or "content" in data):
            raise ValueError
    except ValueError:
        handler.json({"error": "invalid_body"}, 400)
        handler.discard_rejected_body(size)
        return
    try:
        blob = handler.rfile.read(size)
    except OSError:
        return
    if len(blob) != size:
        handler.json({"error": "invalid_body"}, 400)
        return
    handle(handler, data, upload=blob)


def handle(handler, data, *, upload=None):
    server = handler.server
    projects = server.browser_projects
    try:
        _available(server, projects)
        if data.get("action") == "inspect_speakers":
            _check(upload is None and set(data) == {"action", "workspace", "locale", "stamp", "sha256"})
            # The inspector takes the same non-reentrant project lock itself.
            result = inspect_speaker_state(server, data["workspace"], preview=data)
        else:
            with projects.lock:
                result = _dispatch(server, projects, data, upload=upload)
    except _Conflict:
        handler.json({"error": "portable_conflict"}, 409)
    except _Refused:
        handler.json({"error": "portable_unavailable"}, 403)
    except OverflowError:
        handler.json({"error": "portable_size"}, 413)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, IndexError) as exc:
        error = {"error": "portable_invalid"}
        if hasattr(exc, "portable_language"):
            error["language"] = exc.portable_language
        if hasattr(exc, "backup_guidance"):
            error["guidance"] = exc.backup_guidance
        if getattr(exc, "portable_reason", None) == "changed":
            error.update(error="portable_changed", retryable=True)
            handler.json(error, 409)
        else:
            handler.json(error, 422)
    else:
        if isinstance(result, tuple):
            blob, pin = result
            handler.reply(blob, "application/octet-stream", headers={"X-SAID-Portable-SHA256": pin})
        else:
            handler.json(result)
