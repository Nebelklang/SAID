"""Shared inbox operations for the browser, shell, and MCP."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
from uuid import uuid4

from said.core.bible import QUERIES, STATE
from said.core.jobs import project_lock, write_receipt
from said.core.provenance import hash_json, now
from said.review.files import read_stable_bytes
from said.review.store import CHOICES, canonical
from said.text import job
from said.text.migration import PATHS, read_state
from said.text.protection import compare

from .workspaces import document, local_path, plain, source_fields

REQUESTS = "inbox/agent-requests.jsonl"
SIGHT = source_fields()["speaker_questions"]
ANSWERS = source_fields()["speaker_answers"]
KINDS = {"adaptation_approval", "speaker_uncertain", "listening_ab"}
CLUSTER_ANSWER_AUTHOR = "stimmcluster"
SIMPLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}\Z")
CLUSTER = re.compile(source_fields()["cluster_pattern"])
REQUEST_LIMIT = 256 * 1024
LEDGER_LIMIT = 16 * 1024 * 1024


class Conflict(ValueError):
    kind = "conflict"

    def __init__(self, card, *, allow_revision=True):
        super().__init__("The item changed")
        self.card = {"version": card["version"], "current_decision": card["decision"],
                     "can_supersede": allow_revision and bool(card["decision"])}


def objects(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    return value


def short(value, limit=2000, *, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError("Invalid text field")
    return value


def identifier(value):
    if not isinstance(value, str) or not SIMPLE_ID.fullmatch(value):
        raise ValueError("Invalid identifier")
    return value


def canonical_role(value):
    value = short(value, 120, required=True).strip().lower()
    if not SIMPLE_ID.fullmatch(value) or CLUSTER.search(value) or value in source_fields()["unknown_roles"]:
        raise ValueError("Choose a canonical role, not a transient cluster")
    return value


def confidence(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0.5 <= value <= 1:
        raise ValueError("Confidence must be between 0.5 and 1")
    return value


def text_config(root):
    for relative in PATHS.values():
        local_path(root, relative)
    config = document(root, "text-job.json", {}) or {}
    for key in ("source", "reference"):
        if isinstance(config.get(key), dict) and config[key].get("path"):
            plain(Path(config[key]["path"]))
    local_path(root, STATE)
    local_path(root, QUERIES)
    return config


def _checked_lock(root, stage):
    for name in (".said-project.guard", ".said-project.lock", ".episode-run.lock"):
        local_path(root, name)
    return project_lock(root, stage, thread_wait=2.0)


def _requests(ws):
    path = local_path(ws.root, REQUESTS)
    try:
        raw = read_stable_bytes(path, limit=LEDGER_LIMIT)
    except FileNotFoundError:
        return {}
    rows = {}
    for line in raw.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            # A reader may see the tail of an external append in progress.
            continue
        if not line.strip():
            continue
        row = objects(json.loads(line), "Request")
        if row.get("schema") != "said.inbox.request.v1" or row.get("kind") not in KINDS:
            raise ValueError("Invalid inbox request")
        key = identifier(row.get("request_id"))
        if key in rows:
            raise ValueError("Duplicate inbox request")
        rows[key] = row
    return rows


def _target(row):
    refs = row.get("target_refs")
    if not isinstance(refs, list) or len(refs) != 1:
        raise ValueError("Supply one target reference")
    return short(refs[0], 300, required=True)


def _evidence(ws, row):
    verified = []
    refs = row.get("evidence_refs", [])
    if not isinstance(refs, list) or len(refs) > 16:
        raise ValueError("Invalid evidence references")
    for ref in refs:
        path = local_path(ws.root, ref["path"])
        actual = hashlib.sha256(read_stable_bytes(path, limit=16 * 1024 * 1024)).hexdigest()
        if actual != ref.get("sha256"):
            raise ValueError("Declared evidence changed")
        verified.append(actual)
    return verified


def _media(ws, row):
    target = row["target"]
    if not SIMPLE_ID.fullmatch(target):
        return {}
    result = {}
    frames = row.get("frames", [])
    for index, name in enumerate(frames[:3]):
        relative = Path(SIGHT).parent / name
        path = local_path(ws.root, relative)
        if path.suffix.casefold() in {".jpg", ".jpeg", ".png"} and path.is_file():
            result[f"frame-{index + 1}"] = relative
    if row.get("original_audio"):
        relative = Path(row["original_audio"])
        if relative.suffix.casefold() == ".wav" and local_path(ws.root, relative).is_file():
            result["original"] = relative
    return result


def _legacy_record(row, decision):
    timestamp = row.get("created_at") or row.get("at") or ""
    return {"id": hash_json(row), "choice": decision, "by": row.get("by") or row.get("author") or "local",
            "channel": "cli", "created_at": timestamp}


def _sight_state(ws):
    questions = document(ws.root, SIGHT, {}) or {}
    answers = document(ws.root, ANSWERS, {}) or {}
    return {q["id"]: q for q in questions.get("questions", [])}, answers


def _text_state(ws):
    config = text_config(ws.root)
    if not config:
        return {}, {}, {}, {}, {}
    rows = {r["id"]: r for r in read_state(ws.root, "inventory").get("entries", [])}
    questions = {q["question_id"]: q for q in read_state(ws.root, "questions").get("questions", [])}
    answers = {}
    for answer in read_state(ws.root, "answers").get("answers", []):
        answers.setdefault(answer["question_id"], []).append(answer)
    return config, rows, questions, answers, read_state(ws.root, "translations")


def _short_id(prefix, name):
    return prefix + "-" + hashlib.sha256(name.encode()).hexdigest()[:20]


def _cluster_suggestion(answer):
    return not answer.get("review") and answer.get("by") == CLUSTER_ANSWER_AUTHOR


def _speaker_item(ws, target, question, answers, request):
    question = question or {}
    data = {**question, **request.get("speaker", {}), "target": target}
    media = _media(ws, data)
    scene = data.get("scene") or {}
    archived = bool(data.get("archive") or (data.get("occ") or {}).get("arch"))
    present = scene.get("present", [])[:20]
    candidates = data.get("candidates") or []
    real_candidates = [r["role"] if isinstance(r, dict) else r for r in candidates]
    roles = set()
    for candidate in [*present, *real_candidates]:
        try:
            roles.add(canonical_role(candidate))
        except ValueError:
            continue
    ranked = data.get("voice") or data.get("neighbours") or [r for r in candidates if isinstance(r, dict)]
    score = [] if archived else [{k: r[k] for k in ("role", "similarity", "sim", "score", "share") if k in r}
                                for r in ranked[:12]]
    visible = {"text": data.get("text") or "", "original": data.get("original"),
               "roles": sorted(roles), "archive": archived,
               "similarity": score, "politeness": data.get("politeness") or data.get("register"),
               "scene": {"before": scene.get("before", [])[-5:], "after": scene.get("after", [])[:5],
                         "present": present}, "media": list(media)}
    actual = answers.get("answers", {}).get(target) or {}
    current = actual.get("review")
    suggestion = None
    if actual and not current:
        try:
            role = canonical_role(actual.get("role"))
            certainty = confidence(actual.get("confidence"))
        except ValueError:
            pass
        else:
            if not _cluster_suggestion(actual):
                current = _legacy_record(actual, "confirm")
            elif not archived:
                suggestion = {"role": role, "confidence": certainty}
    # Hold is an explicit decision, but it doesn't claim a speaker.
    return visible, current, media, suggestion


def _entry_progress(question, history):
    ids = question["ids"]
    covered = set()
    for answer in history:
        scope = answer["scope"]
        if scope.get("kind") == "entry" and len(scope.get("ids", [])) < len(ids):
            covered.update(scope["ids"])
    return [key for key in ids if key not in covered]


def _text_item(target, request, config, rows, questions, answers, translations):
    history = [r for r in translations.get("review_history", []) if r.get("target") == target]
    if target in questions:
        q = questions[target]
        candidates = [{"text": r["text"]} for r in q.get("candidates", [])]
        saved = [r for r in answers.get(target, []) if r.get("scope", {}).get("kind") != "entry"
                 or set(r["scope"].get("ids", [])) >= set(q["ids"])]
        current = (saved[-1].get("review") or _legacy_record(saved[-1], "approve")) if saved else None
        if history and (not current or history[-1]["created_at"] > current["created_at"]):
            current = history[-1]
        visible = {"source": q["source"], "proposals": candidates, "question": True}
        if q.get("kind") == "ambiguous" and len(q["ids"]) > 1:
            remaining = _entry_progress(q, answers.get(target, []))
            visible["occurrences"] = len(q["ids"])
            visible["available"] = len(remaining)
            visible["entry"] = (remaining or q["ids"])[0]
        return visible, current
    row = rows.get(target)
    if row is None:
        raise KeyError(target)
    previous = translations.get("translations", {}).get(target, {})
    current = history[-1] if history else None
    if previous and (not current or (previous.get("review_id") != current["id"]
                     and previous.get("created_at", "") > current["created_at"])):
        current = _legacy_record(previous, "approve")
    return {"source": row["source"], "tokens": row["tokens"], "question": False,
            "profile": config.get("profile"), "proposals": request.get("proposals", []) or
            ([{"text": previous["text"]}] if previous else ([{"text": row["reference"]}] if row.get("reference") else [])),
            "timing": request.get("timing", {}), "landmarks": request.get("landmarks", []),
            "pauses": request.get("pauses", []), "nonverbal": request.get("nonverbal", []),
            "translation": previous.get("text"), "validation": previous.get("validation")}, current


def _binding_media(ws, media):
    result = {}
    for name, relative in media.items():
        path = local_path(ws.root, relative)
        result[name] = hashlib.sha256(read_stable_bytes(path, limit=16 * 1024 * 1024)).hexdigest()
    return result


def _finish(ws, item, prior, binding, request):
    digest = hash_json(binding)
    matching = prior if prior and prior.get("binding", digest) == digest else None
    item.update(binding=digest, version=hash_json([digest, prior and prior["id"]]),
                decision=matching, previous_decision=prior if prior and not matching else None)
    if request:
        # A new request about an already decided target needs a new revision.
        item["resolved"] = bool(matching and
                                (matching.get("request_id") == item["id"] or
                                 (matching["created_at"] >= request.get("created_at", "")
                                  and item["version"] != request.get("expected_version"))))
    else:
        item["resolved"] = bool(matching and matching["choice"] != "hold")
    return item


class Inbox:
    def __init__(self, ws, projects=None):
        self.ws = ws
        self.projects = projects

    @staticmethod
    def _review_card(key, case, *, resolved=False):
        return {"id": key, "target": key, "kind": "listening_ab",
                "title": case["line"] if case["blind"] else case["title"], "blocking": False,
                "resolved": resolved, **({"mix_preview": True} if "mix_preview" in case else {})}

    def _request_cards(self):
        return {key: {"id": key, "target": _target(row), "kind": row["kind"], "title": row["summary"],
                      "blocking": row["blocking"], "resolved": False, "request": row}
                for key, row in _requests(self.ws).items()}

    def _index(self, *, request_status=False, requests=None):
        ws = self.ws
        if requests is None:
            requests = self._request_cards()
        if ws.review:
            index = {key: self._review_card(key, case) for key, case in ws.review.cases.items()}
        else:
            questions, answers = _sight_state(ws)
            config, rows, text_questions, text_answers, translated = _text_state(ws)
            index = {}
            for key, q in questions.items():
                card = _short_id("speaker", key)
                actual = answers.get("answers", {}).get(key, {})
                try:
                    canonical_role(actual.get("role"))
                    confidence(actual.get("confidence"))
                    done = not _cluster_suggestion(actual)
                except ValueError:
                    done = False
                index[card] = {"id": card, "target": key, "kind": "speaker_uncertain", "title": key,
                               "blocking": True, "resolved": done}
            for key, q in text_questions.items():
                card = _short_id("question", key)
                applied = set()
                for answer in text_answers.get(key, []):
                    scope = answer.get("scope", {})
                    applied.update(scope.get("ids", q["ids"]))
                index[card] = {"id": card, "target": key, "kind": "adaptation_approval", "title": q["source"][:160],
                               "blocking": True, "resolved": set(q["ids"]) <= applied}
            for key, value in translated.get("translations", {}).items():
                if key in rows and value.get("validation", {}).get("ok") is False:
                    card = _short_id("adaptation", key)
                    index[card] = {"id": card, "target": key, "kind": "adaptation_approval", "title": key,
                                   "blocking": True, "resolved": False}
            for key, row in rows.items():
                if row.get("reference") and key not in translated.get("translations", {}):
                    card = _short_id("adaptation", key)
                    index[card] = {"id": card, "target": key, "kind": "adaptation_approval", "title": key,
                                   "blocking": True, "resolved": False}
        for key, card in requests.items():
            if request_status:
                r, target = card["request"], card["target"]
                try:
                    if not ws.review and r["kind"] == "speaker_uncertain":
                        actual = answers.get("answers", {}).get(target)
                        existing = (actual.get("review") or _legacy_record(actual, "confirm")) if actual else None
                    elif not ws.review and r["kind"] == "adaptation_approval":
                        existing = _text_item(target, r, config, rows, text_questions, text_answers, translated)[1]
                    else:
                        existing = None
                except KeyError:
                    existing = None
                card["resolved"] = self._request_resolved(key, r, existing)
            index[key] = card
        return index

    @staticmethod
    def _request_resolved(key, request, existing):
        return bool(existing and (existing.get("request_id") == key or
                                  existing["created_at"] >= request.get("created_at", "")))

    def _request_listening_targets(self, requests):
        targets = {}
        for key, card in requests.items():
            if card["kind"] == "listening_ab":
                try:
                    targets[key] = self._review_target(card["target"])
                except KeyError:
                    pass
        return targets

    def _review_resolved(self, card, event):
        request = card.get("request")
        if request is None:
            return event is not None
        return self._request_resolved(card["id"], request, self._review_record(event))

    def blockers(self):
        if not self.ws.review:
            return sum(card["blocking"] and not card["resolved"]
                       for card in self._index(request_status=True).values())
        # Generated listening cards carry no production blocker. Recheck only
        # explicit blocking requests, including comparison aliases.
        requests = {key: card for key, card in self._request_cards().items() if card["blocking"]}
        if not requests:
            return 0
        targets = self._request_listening_targets(requests)
        rows, _ = self.ws.review.events() if targets else ([], [])
        decided = self.ws.review.queue_decisions(rows, set(targets.values()))
        return sum(not self._review_resolved(card, decided.get(targets.get(key))) for key, card in requests.items())

    def _review_items(self, *, kind, offset, limit, pending, anchor, review_page):
        review = self.ws.review
        requests = self._request_cards()
        targets = self._request_listening_targets(requests)
        rows, _ = review.events()
        recorded = {row["case_id"] for row in rows if row["kind"] == "decision"}
        case_order = {key: index for index, key in enumerate(review.cases)}

        def target(card):
            return targets.get(card["id"]) if "request" in card else card["id"]

        candidates = [card for card in self._index(requests=requests).values() if not kind or card["kind"] == kind]
        # Prior observations are an ordering hint only. Use stable page
        # boundaries even when verification changes an individual status.
        candidates.sort(key=lambda c: (target(c) in recorded, not c["blocking"],
                                       case_order.get(c["id"], len(case_order)), c["id"]))
        bounded = not pending or review_page
        if bounded:
            offset = self._anchor_offset(candidates, offset, limit, anchor)
            page = candidates[offset:offset + limit]
        else:
            page = candidates
        blocking = [card for card in requests.values() if card["blocking"] and (not kind or card["kind"] == kind)]
        selected = {target(card) for card in (*page, *blocking)} & recorded
        decided = review.queue_decisions(rows, selected)

        def resolved(card):
            return self._review_resolved(card, decided.get(target(card)))

        items = []
        for card in page:
            current = resolved(card)
            if not pending or not current:
                items.append({**{k: card[k] for k in ("id", "kind", "title", "blocking")}, "resolved": current})
        items.sort(key=lambda row: (row["resolved"], not row["blocking"],
                                    case_order.get(row["id"], len(case_order)), row["id"]))
        if bounded:
            scan_size = len(candidates)
            complete = offset == 0 and scan_size <= limit
            total = (len(items) if complete else None) if pending else scan_size
        else:
            scan_size = total = len(items)
            offset = self._anchor_offset(items, offset, limit, anchor)
            items = items[offset:offset + limit]
        return {"items": items, "total": total, "blockers": sum(not resolved(card) for card in blocking),
                "cursor": offset, "next_cursor": offset + limit if offset + limit < scan_size else None}

    @staticmethod
    def _anchor_offset(rows, offset, limit, anchor):
        if anchor is not None:
            for index, row in enumerate(rows):
                if row["id"] == anchor:
                    return index // limit * limit
        return offset

    def items(self, *, kind=None, offset=0, limit=50, pending=False, anchor=None, review_page=False):
        if (kind and kind not in KINDS) or type(offset) is not int or type(limit) is not int or not 0 <= offset or not 1 <= limit <= 100:
            raise ValueError("Invalid inbox page")
        if anchor is not None:
            identifier(anchor)
        if self.ws.review:
            return self._review_items(kind=kind, offset=offset, limit=limit, pending=pending,
                                      anchor=anchor, review_page=review_page)
        rows = []
        for card in self._index(request_status=True).values():
            if kind and card["kind"] != kind:
                continue
            rows.append({k: card[k] for k in ("id", "kind", "title", "blocking", "resolved")})
        blockers = sum(r["blocking"] and not r["resolved"] for r in rows)
        rows = sorted((r for r in rows if not pending or not r["resolved"]),
                      key=lambda r: (r["resolved"], not r["blocking"], r["id"]))
        if anchor is not None:
            for index, row in enumerate(rows):
                if row["id"] == anchor:
                    offset = index // limit * limit
                    break
        return {"items": rows[offset:offset + limit], "total": len(rows), "blockers": blockers,
                "cursor": offset, "next_cursor": offset + limit if offset + limit < len(rows) else None}

    @staticmethod
    def _review_record(row):
        if not row:
            return None
        return {"id": row["id"], "choice": row["choice"], "created_at": row["timestamp"],
                "by": "local", "channel": "cli", **row.get("provenance", {})}

    def _review_target(self, target):
        cases = self.ws.review.cases
        if target in cases:
            return target
        if target.startswith("line:"):
            matches = [key for key, case in cases.items() if case["line"] == target[5:]]
            if len(matches) == 1:
                return matches[0]
        raise KeyError(target)

    def _lookup_card(self, key):
        review = self.ws.review
        if review is None:
            return self._index()[key]
        requests = self._request_cards()
        if key in review.cases and key not in requests:
            # The detail view reads the observations and determines the current decision.
            return self._review_card(key, review.cases[key])
        return self._index(requests=requests)[key]

    def _card(self, key, *, request=None):
        ws = self.ws
        if request is None:
            item = self._lookup_card(key)
            request = item.pop("request", {})
        else:
            item = {"id": key, "target": _target(request), "kind": request["kind"],
                    "title": request["summary"], "blocking": request["blocking"]}
        kind, target = item["kind"], item["target"]
        evidence = _evidence(ws, request)
        media = {}
        if kind == "listening_ab":
            if ws.review is None:
                raise ValueError("Listening requests require a review workspace")
            target = self._review_target(target)
            item["target"] = target
            visible = ws.review.view(target)
            current = next((r for r in reversed(visible["history"]) if r["current"]), None)
            current = self._review_record(current)
            binding = [kind, target, visible["version"]]
        elif kind == "speaker_uncertain":
            questions, answers = _sight_state(ws)
            if target not in questions and "speaker" not in request:
                raise KeyError(target)
            visible, current, media, suggestion = _speaker_item(ws, target, questions.get(target), answers, request)
            if suggestion:
                item["speaker_suggestion"] = suggestion
            binding = [kind, target, visible, _binding_media(ws, media), evidence]
        else:
            config, rows, questions, answers, translations = _text_state(ws)
            visible, current = _text_item(target, request, config, rows, questions, answers, translations)
            if visible.get("available") and ws.id in getattr(self.projects, "dubforge", {}):
                from .dubforge_import import group_context

                q = questions[target]
                visible["group"] = group_context(self.projects, ws, q, _entry_progress(q, answers.get(target, [])))
            policy = document(ws.root, STATE, None)
            binding = [kind, target, visible["source"], config.get("source", {}).get("sha256"),
                       config.get("profile"), hash_json(policy) if policy is not None else None,
                       {k: visible[k] for k in ("timing", "landmarks", "pauses", "nonverbal") if k in visible}, evidence]
        if visible.get("available", 0) < visible.get("occurrences", 0):
            binding.append(hash_json(answers.get(target, [])))
        item["detail"] = visible
        item["read_only"] = ws.read_only
        card = _finish(ws, item, current, binding, request)
        if not request and visible.get("available") == 0:
            card["resolved"] = True
        return card, media

    def card(self, key):
        return self._card(key)[0]

    def media(self, key, label):
        _, media = self._card(key)
        path = local_path(self.ws.root, media[label])
        payload = read_stable_bytes(path, limit=16 * 1024 * 1024)
        return path.suffix.casefold(), payload

    def add(self, data, *, channel):
        data = objects(data, "Request")
        key = identifier(data.get("request_id"))
        if data.get("kind") not in KINDS or type(data.get("blocking")) is not bool:
            raise ValueError("Invalid inbox request kind or blocker")
        if self.ws.read_only:
            raise ValueError("Workspace is read-only")
        actor = short(data.get("created_by"), 120, required=True)
        allowed = {"schema", "kind", "blocking", "request_id", "target_refs", "summary", "proposals",
                   "evidence_refs", "created_by", "timing", "landmarks", "pauses", "nonverbal", "speaker",
                   "expected_version", "created_at", "channel"}
        if set(data) - allowed or data.get("schema", "said.inbox.request.v1") != "said.inbox.request.v1":
            raise ValueError("Unknown request fields")
        row = {**data, "schema": "said.inbox.request.v1", "summary": short(data.get("summary"), 300, required=True),
               "created_by": actor, "channel": channel}
        proposals = row.get("proposals", [])
        if not isinstance(proposals, list) or len(proposals) > 10:
            raise ValueError("Invalid proposals")
        for proposal in proposals:
            short(objects(proposal, "Proposal").get("text"))
        if len(canonical(row)) > REQUEST_LIMIT - 512:
            raise ValueError("Request is too large")
        with _checked_lock(self.ws.root, "inbox-add"):
            existing = _requests(self.ws).get(key)
            if existing:
                ignored = {"created_at", "expected_version"}
                if {k: v for k, v in row.items() if k not in ignored} != {k: v for k, v in existing.items() if k not in ignored}:
                    raise ValueError("Request ID already binds another request")
                return self.card(key)
            if key in self._index():
                raise ValueError("Request ID collides with an existing card")
            card, _ = self._card(key, request=row)
            if row.get("expected_version") and row["expected_version"] != card["version"]:
                raise Conflict(card)
            row.update(expected_version=card["version"], created_at=now())
            encoded = canonical(row) + b"\n"
            path = local_path(self.ws.root, REQUESTS)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a+b") as stream:
                end = stream.seek(0, os.SEEK_END)
                if end + len(encoded) > LEDGER_LIMIT:
                    raise ValueError("Request ledger is full")
                if end:
                    stream.seek(-1, os.SEEK_END)
                    if stream.read(1) != b"\n":
                        raise ValueError("Request ledger has an incomplete tail")
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
        return self.card(key)

    def listening_target(self, key):
        item = self._index()[key]
        if self.ws.review is None or item["kind"] != "listening_ab":
            raise ValueError("Playback requires a listening comparison")
        return self._review_target(item["target"])

    def play(self, key, data):
        target = self.listening_target(key)
        result = self.ws.review.append(target, {**data, "kind": "play"}, persist=not self.ws.read_only,
                                       include_view=False)
        return {"playback": result["playback"]}

    def dry_run(self, key, data):
        card = self.card(key)
        if data.get("expected_version") != card["version"]:
            raise Conflict(card)
        if card["kind"] == "adaptation_approval":
            text = short(data.get("text"), required=True)
            if card["detail"]["question"]:
                return compare(card["detail"]["source"], text, text_config(self.ws.root)["profile"])
            return job.preview_candidate(self.ws.root, card["target"], text)[1]
        raise ValueError("Dry-run is available for text approvals")

    def decide(self, key, data, *, channel):
        data = objects(data, "Decision")
        allowed = {"by", "choice", "expected_version", "input_binding", "supersedes", "text", "reason",
                   "role", "confidence", "evidence", "settings"}
        if set(data) - allowed:
            raise ValueError("Unknown decision fields")
        if self.ws.read_only:
            raise ValueError("Workspace is read-only")
        actor = short(data.get("by"), 120, required=True).strip()
        if self.ws.review:
            item = self._lookup_card(key)
            if item["kind"] == "listening_ab":
                target = self._review_target(item["target"])
                if "mix_preview" in self.ws.review.cases[target]:
                    raise ValueError("A mix preview cannot record a comparison decision")
        choice = short(data.get("choice"), 30, required=True)
        expected = short(data.get("expected_version"), 64, required=True)
        supersedes = data.get("supersedes")
        if supersedes is not None:
            identifier(supersedes)
        with _checked_lock(self.ws.root, "inbox-decision"):
            card = self.card(key)
            current = card["decision"]
            prior = current or card["previous_decision"]
            if data.get("input_binding", card["binding"]) != card["binding"]:
                raise Conflict({**card, "decision": prior}, allow_revision=False)
            group = card["detail"].get("group")
            if choice == "approve" and group:
                if group.get("unavailable"):
                    raise ValueError("Check the linked dialogue before approving")
                confirmation = objects(data.get("evidence", {}), "Occurrence review")
                if len(group["entries"]) > 1 and not confirmation.get("occurrence_review"):
                    raise ValueError("Confirm the shared decision first")
                if confirmation and confirmation != {"occurrence_review": group["review"]}:
                    raise Conflict({**card, "decision": prior}, allow_revision=False)
            value = self._value(card, choice, data)
            agreed = current and current["choice"] == choice and current.get("value") == value
            if agreed and (card["resolved"] or expected != card["version"]):
                return {"status": "unchanged_agreed", "card": card}
            if expected != card["version"] or (prior and supersedes != prior["id"]) or (supersedes and not prior):
                raise Conflict({**card, "decision": prior}, allow_revision=bool(current or expected == card["version"]))
            record = {"schema": "said.inbox.decision.v1", "id": uuid4().hex,
                      "choice": choice, "value": value, "by": actor, "channel": channel,
                      "input_version": expected, "binding": card["binding"], "created_at": now(),
                      "target": card["target"], "request_id": key}
            if prior:
                record["supersedes"] = prior["id"]
            self._save(card, data, record)
        return {"status": "saved", "card": self.card(key)}

    def _value(self, card, choice, data):
        kind = card["kind"]
        if kind == "listening_ab" and choice in CHOICES:
            return None
        if kind == "speaker_uncertain" and choice in {"confirm", "hold"}:
            evidence = objects(data.get("evidence", {}), "Speaker assessment")
            mouth = evidence.get("mouth_moves")
            if mouth is not None and type(mouth) is not bool:
                raise ValueError("Invalid mouth movement assessment")
            reason = short(evidence.get("reason", ""))
            if choice == "hold":
                return {"reason": reason}
            role = canonical_role(data.get("role"))
            candidates = card["detail"]["roles"]
            if candidates and role not in candidates:
                raise ValueError("Role is outside the scene registry")
            visible = card["detail"]
            return {"role": role, "confidence": confidence(data.get("confidence")),
                    "evidence": {"mouth_moves": mouth, "reason": reason, "archive": visible["archive"],
                                 "context": bool(visible["scene"]["before"] or visible["scene"]["after"]),
                                 "politeness": visible["politeness"],
                                 "similarity": bool(visible["similarity"])}}
        if kind == "adaptation_approval" and choice == "approve":
            text = short(data.get("text"), required=True)
            if card["detail"]["question"]:
                return text
            return job.preview_candidate(self.ws.root, card["target"], text)[0]
        if kind == "adaptation_approval" and choice == "rework":
            return short(data.get("reason", ""))
        raise ValueError("Invalid choice")

    def _save(self, card, data, record):
        ws, kind, target = self.ws, card["kind"], card["target"]
        choice, value = record["choice"], record["value"]
        if kind == "listening_ab":
            ws.review.append(target, {"kind": "decision", "choice": choice,
                                      "version": card["detail"]["version"], "settings": data.get("settings")},
                             provenance={k: v for k, v in record.items() if k not in {"id", "schema"}})
        elif kind == "speaker_uncertain":
            existing = document(ws.root, ANSWERS, {}) or {}
            answers = existing.get("answers", {})
            previous = answers.get(target)
            history = existing.get("review_history", [])
            if previous and not previous.get("review"):
                choice = "suggestion" if _cluster_suggestion(previous) else "confirm"
                history = [*history, {"target": target, **_legacy_record(previous, choice), "value": previous}]
            answers[target] = {"role": value.get("role", ""), "confidence": value.get("confidence", 0),
                               "reason": value.get("reason") or value.get("evidence", {}).get("reason") or "",
                               "by": record["by"], "at": record["created_at"], "review": record}
            write_receipt(local_path(ws.root, ANSWERS), {"schema": source_fields()["speaker_answer_schema"],
                                                         "answers": answers, "review_history": [*history, record]})
        elif card["detail"]["question"] and choice == "approve":
            ids = read_state(ws.root, "questions")["questions"]
            question = next(q for q in ids if q["question_id"] == target)
            remaining = _entry_progress(question, [a for a in read_state(ws.root, "answers").get("answers", [])
                                                  if a["question_id"] == target])
            if not remaining:
                raise ValueError("Individual answers must be edited in the dialogue editor")
            job.answer(ws.root, target, value, {"kind": "entry", "ids": remaining}, record["by"], review=record)
        elif choice == "approve":
            _, check = job.preview_candidate(ws.root, target, value)
            if not check["ok"]:
                raise ValueError("; ".join(check["errors"]))
            result = job.accept(ws.root, {target: value}, record["by"], review=record)
            if result["rejected"]:
                raise ValueError("Candidate failed validation")
        else:
            receipt = read_state(ws.root, "translations")
            write_receipt(local_path(ws.root, PATHS["translations"]),
                          {"schema": "said.text.translations.v1",
                           "review_history": [*receipt.get("review_history", []), record]})
