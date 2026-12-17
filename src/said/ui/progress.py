"""Read the existing progress, lock, and resource receipts."""
from __future__ import annotations

import http.client
import secrets
import json
import math
import re
import time
from collections import Counter
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from statistics import median

from said.core.bible import STATE as BIBLE_STATE
from said.core.jobs import JobLockedError, holder_alive
from said.core.provenance import hash_bytes
from said.review.files import read_stable_bytes
from said.text import job
from said.text.migration import RECEIPT_PATHS, read_state, receipt_paths

from .inbox import ANSWERS, REQUESTS, SIGHT, text_config
from .workspaces import DOCUMENT_LIMIT, document, local_path, source_fields

PIPELINE = "pipeline/status.json"
PIPELINE_SCHEMA = "said.pipeline.status.v1"
PIPELINE_STAGE_LIMIT = 40
DIALOGUE_VERIFY_STAGE = "dialogue_verify"
CHAPTER_COVERAGE_STAGE = "dialogue_chapter_coverage"
MULTI_SCENE_REFINEMENT_STAGE = "multi_scene_refinement"
DRAMA3_RENDER_STAGE = "drama3_render"
DRAMA3_QC_STAGE = "drama3_qc"
DRAMA3_STAGES = (DRAMA3_RENDER_STAGE, DRAMA3_QC_STAGE)
AUXILIARY_STAGES = (DIALOGUE_VERIFY_STAGE, CHAPTER_COVERAGE_STAGE, MULTI_SCENE_REFINEMENT_STAGE, *DRAMA3_STAGES)
LOCK = ".said-project.lock"
CANARY = "pipeline/canary.json"
LEASE = "pipeline/gpu.lock.owner.json"
ETA_MAX_AGE_SECONDS = 30
ETA_SAMPLE_WINDOW_SECONDS = 120
ETA_MIN_SPAN_SECONDS = 10


@lru_cache(maxsize=1)
def episode_stages():
    return json.loads(files(__package__).joinpath("i18n/de/episode.json").read_text(encoding="utf-8"))


def watched(ws):
    if ws.review:
        return {"inbox.updated": {REQUESTS, "_observations"}}
    return {
        "inbox.updated": {REQUESTS, SIGHT, ANSWERS, *RECEIPT_PATHS, "05-context/queries.json"},
        "receipt.changed": {PIPELINE, CANARY, LEASE, "episode.json", BIBLE_STATE, *RECEIPT_PATHS,
                            *(r["receipt"] for r in episode_stages())},
        "lock.changed": {LOCK},
    }


def gpu_status():
    # Fixed local gateway, GET only. Never reserve a lease or start a worker.
    client = http.client.HTTPConnection("127.0.0.1", 18090, timeout=0.4)
    try:
        client.request("GET", "/gateway/status")
        response = client.getresponse()
        if response.status != 200:
            return {"state": "unmeasured"}
        payload = response.read(256 * 1024 + 1)
        if len(payload) > 256 * 1024:
            return {"state": "unmeasured"}
        data = json.loads(payload)
        if not isinstance(data, dict) or not isinstance(data.get("exklusiv"), dict):
            return {"state": "unmeasured"}
        exclusive = data["exklusiv"]
        lease = exclusive.get("lease")
        if "lease" not in exclusive or lease is not None and not isinstance(lease, dict):
            return {"state": "unmeasured"}

        backends = data.get("backends")
        queue = backends.get("lokal-exklusiv") if isinstance(backends, dict) else None
        waiting = queue.get("wartet") if isinstance(queue, dict) else None
        queued = len(waiting) if isinstance(waiting, list) else None
        if not lease and queued is None:
            return {"state": "unmeasured"}

        evaluation = exclusive.get(source_fields()["gpu_evaluation"])
        free = None
        if isinstance(evaluation, dict):
            stamp = evaluation.get(source_fields()["timestamp"])
            amount = evaluation.get("vram_frei_mib")
            now = time.time()
            if (type(stamp) in (int, float) and now - 30 <= stamp <= now
                    and type(amount) in (int, float) and 0 <= amount <= 2**53 - 1):
                free = amount
        owner = next((lease[field] for field in ("client", "owner")
                      if isinstance(lease.get(field), str) and lease[field]), None) if lease else None
        return {"state": "active" if lease else ("queued" if queued else "no_gateway_lease"),
                "owner": owner, "queued": queued, "free_mib": free}
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        return {"state": "unmeasured"}
    finally:
        client.close()


def _episode(ws):
    specs = episode_stages()
    try:
        from game_dubbing_pipeline.episode import STAGE_BY_ID, ladder
    except ImportError:
        # Standalone installs can display existing receipts without asserting freshness.
        return [dict(stage=r["id"], receipt=r["receipt"], state="unverified" if
                     local_path(ws.root, r["receipt"]).is_file() else "missing") for r in specs]
    for spec in specs:
        local_path(ws.root, spec["receipt"])
    mapping = {r["legacy"]: r["id"] for r in specs}
    return [{"stage": mapping[r.stage.id], "receipt": r.stage.receipt, "state": r.state,
             "ready": r.ready, "digest": r.digest, "reasons": list(r.stale_reasons)[:6]}
            for r in ladder(ws.root, stages=tuple(STAGE_BY_ID[key] for key in mapping))]


def native_pack_receipt(row):
    digest = row.get("digest")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    receipt = f"pipeline/native-pack-{digest}.json"
    return receipt if row.get("receipt") == receipt else None


def _native_pack_attempt(ws, row, receipt):
    proof_path = local_path(ws.root, receipt)
    proof_bytes = read_stable_bytes(proof_path, limit=DOCUMENT_LIMIT)
    if hash_bytes(proof_bytes) != row["digest"]:
        raise ValueError("Native pack receipt changed")
    evidence = json.loads(proof_bytes)
    if (evidence["workspace_id"] != ws.id or evidence["state"] != row.get("state")
            or [evidence["reason"]] != row.get("reasons")):
        raise ValueError("Native pack receipt does not match the workspace and stage")
    reason = evidence["reason"]
    state = evidence["state"]
    result = evidence["result"]
    payload = None
    if state == "blocked":
        if (reason not in {"native_publication_blocked", "adaptation_required"}
                or result["ok"] is not False or result["error"]["kind"] != reason):
            raise ValueError("Invalid native pack rejection")
    else:
        if (state, reason) not in {("fresh", "kept_original"), ("fresh", "native_pack_ready"),
                                   ("partial", "pending_review")}:
            raise ValueError("Invalid native pack outcome")
        ref = evidence["pack_receipt"]
        if result["ok"] is not True or result["receipt"] != ref["path"]:
            raise ValueError("Native pack outcome does not match its receipt")
        payload = local_path(ws.root, ref["path"]), ref["sha256"]
    stage = {"stage": "native_pack", "state": state, "reasons": [reason], "receipt": receipt,
             "digest": row["digest"]}
    return stage, payload


def _native_pack(ws, row):
    receipt = native_pack_receipt(row)
    if receipt is not None:
        try:
            stage, payload = _native_pack_attempt(ws, row, receipt)
            if payload is None or hash_bytes(read_stable_bytes(payload[0], limit=DOCUMENT_LIMIT)) == payload[1]:
                return stage
        except (OSError, ValueError, TypeError, KeyError):
            pass
    return {"stage": "native_pack", "state": "unverified"}


def pipeline_stages(root):
    receipt = document(root, PIPELINE, {"schema": PIPELINE_SCHEMA})
    if receipt == {}:
        return []
    if not isinstance(receipt, dict) or receipt.get("schema") != PIPELINE_SCHEMA:
        raise ValueError("Invalid pipeline status receipt")
    stages = receipt.get("stages", [])
    if not isinstance(stages, list) or not all(isinstance(row, dict) for row in stages):
        raise ValueError("Invalid pipeline status stages")
    return stages


def _pipeline_stages(root):
    return pipeline_stages(root)[:PIPELINE_STAGE_LIMIT]


def native_pack_watch_row(ws):
    try:
        rows = [row for row in _pipeline_stages(ws.root) if row.get("stage") == "native_pack"]
        return rows[0] if len(rows) == 1 else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def native_pack_target(ws, row, receipt):
    try:
        _, payload = _native_pack_attempt(ws, row, receipt)
        return payload[0].relative_to(ws.root).as_posix() if payload is not None else None
    except (ValueError, TypeError, KeyError):
        return None


def _stage_eta(row, now):
    """Estimate a recent rate only for a consistent series from the active run."""
    if row.get("stage") in (MULTI_SCENE_REFINEMENT_STAGE, *DRAMA3_STAGES):
        input_sha256 = row.get("input_sha256")
        if not isinstance(input_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", input_sha256):
            return None, None
    phase = {DRAMA3_RENDER_STAGE: "render", DRAMA3_QC_STAGE: "qc"}.get(row.get("stage"))
    if phase is not None and row.get("phase") != phase:
        return None, None
    run_id = row.get("run_id")
    measurement = row.get("measurement")
    done, total = row.get("done"), row.get("total")
    if (row.get("state") != "running" or type(done) is not int or type(total) is not int
            or not 0 <= done < total <= 2**53 - 1
            or not isinstance(run_id, str) or not run_id.strip()
            or not isinstance(measurement, dict) or measurement.get("run_id") != run_id
            or type(measurement.get("total")) is not int or measurement["total"] != total):
        return None, None
    unit, samples = measurement.get("unit"), measurement.get("samples")
    if (not isinstance(unit, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", unit)
            or not isinstance(samples, list) or len(samples) < 4):
        return None, None
    latest = samples[-4:]
    if any(not isinstance(sample, dict) for sample in latest):
        return None, None
    points = [(sample.get("observed_at"), sample.get("done")) for sample in latest]
    if any(type(at) not in (int, float) or not now - ETA_SAMPLE_WINDOW_SECONDS <= at <= now
           or type(count) is not int or not 0 <= count <= done for at, count in points):
        return None, None
    last_at, last_done = points[-1]
    valid_until = last_at + ETA_MAX_AGE_SECONDS
    if last_done != done or now >= valid_until or last_at - points[0][0] < ETA_MIN_SPAN_SECONDS:
        return None, None
    rates = []
    for (before_at, before_done), (after_at, after_done) in zip(points, points[1:]):
        if after_at <= before_at or after_done <= before_done:
            return None, None
        rates.append((after_done - before_done) / (after_at - before_at))
    if max(rates) > 2 * min(rates):
        return None, None
    target_at = last_at + (total - done) / median(rates)
    return (target_at, valid_until) if now < target_at else (None, None)


def _portable(ws, lock):
    root = ws.root
    stages = []
    native = None
    rows = _pipeline_stages(root)
    stage_counts = Counter(row["stage"] for row in rows if isinstance(row.get("stage"), str))
    now = time.time()
    for row in rows:
        stage = {k: row[k] for k in ("stage", "receipt", "state", "digest", "reasons", "done", "total") if k in row}
        if stage.get("stage") == "native_pack":
            native = (_native_pack(ws, stage) if native is None else
                      {"stage": "native_pack", "state": "unverified"})
            continue
        relative = stage.get("receipt")
        if relative:
            local_path(root, relative)
        name = stage.get("stage")
        if (name in AUXILIARY_STAGES and stage.get("state") == "running"
                and (not lock or not lock["holder_alive"] or lock.get("stage") != name
                     or not row.get("lock_since") or row["lock_since"] != lock.get("since"))):
            stage["state"] = "paused"
        if name in DRAMA3_STAGES:
            phase = row.get("phase")
            elapsed = row.get("elapsed_seconds")
            if phase in ("waiting", "starting", "render", "qc"):
                stage["phase"] = phase
            if type(elapsed) in (float, int) and 0 <= elapsed <= 2**53 - 1:
                stage["elapsed_seconds"] = elapsed
        target_at, valid_until = (None, None)
        if stage.get("state") == "running" and isinstance(name, str) and stage_counts[name] == 1:
            target_at, valid_until = _stage_eta(row, now)
        remaining = math.ceil(target_at - now) if target_at is not None else None
        stage.update(eta_seconds=remaining, eta_target_at=target_at, eta_valid_until=valid_until)
        stages.append(stage)
    return stages, native


def _verify_text_export(root, source_fresh, relative, *, version=None):
    try:
        receipt = document(root, relative)
    except (OSError, ValueError):
        return "unverified", None, None
    if receipt is None:
        return "missing", None, None
    export_version = job.export_receipt_version(receipt)
    if version is not None and version != export_version:
        return "stale", None, None

    def resolve_target(path):
        return local_path(root, path.relative_to(root))

    def load(path):
        return read_stable_bytes(path, limit=DOCUMENT_LIMIT)

    try:
        payload = job.verify_export_target(root, receipt, source_fresh=source_fresh,
                                           resolve_target=resolve_target, read_target=load if version is not None else None)
    except job.TextJobError as exc:
        return exc.kind, None, None
    return "fresh", export_version, payload


def _text_format(root):
    if not text_config(root):
        raise KeyError("No text workspace")
    value = read_state(root, "config").get("source", {}).get("format")
    if value not in {"json", "locres"}:
        raise ValueError("Unsupported text format")
    return value


def read_text_export(ws, version):
    if ws.review:
        raise KeyError("Review workspaces have no text export")
    extension = _text_format(ws.root)
    freshness = job.status(ws.root)["source_fresh"]
    state, _, payload = _verify_text_export(ws.root, freshness, receipt_paths(ws.root)["export"], version=version)
    return state, payload, extension


def media_payload(ws, version=None):
    """Use only the original timed source or the verified text export."""
    from said.text.format_export import _path

    if (ws.review or not ws.media or not ws.start or ws.start.get("medium") not in ("film","episode","game")
            or ws.kind != "project" or _text_format(ws.root) != "json"):
        raise ValueError("No media transcript")
    if version is None:
        source = job.config(ws.root)["source"]
        path = _path(ws.root.parent / "source.json")
        payload = read_stable_bytes(path, limit=DOCUMENT_LIMIT)
        if Path(source["path"]) != path or hash_bytes(payload) != source["sha256"]:
            raise ValueError("Transcript changed")
    else:
        state, payload, extension = read_text_export(ws, version)
        if state != "fresh" or extension != "json":
            raise ValueError("Translation changed")
    return payload


def media_subtitles(ws, fmt, version=None):
    from said.text.timed_sidecar import render
    return render(media_payload(ws,version), fmt)


def write_text_export(ws, version):
    if ws.review:
        raise KeyError("Review workspaces have no text export")
    from said.core.jobs import project_snapshot
    with project_snapshot(ws.root, thread_wait=2.0):
        return _publish_text_export(ws, version)


def _publish_text_export(ws, version):
    extension = _text_format(ws.root)
    if job.export_revision(ws.root) != version:
        raise job.TextJobError("The workspace changed before export", "stale")
    data = job.status(ws.root)
    if any(data[key] for key in ("pending", "blocked", "rework", "open_questions")):
        raise job.TextJobError("The workspace has unfinished translations", "validation")
    state, _, _ = _verify_text_export(ws.root, data["source_fresh"], receipt_paths(ws.root)["export"])
    if state == "locked":
        raise JobLockedError("Export verification is busy")
    if state == "fresh":
        return False
    folder = Path("export")
    target = local_path(ws.root, folder / f"translation-{secrets.token_hex(12)}.{extension}")
    job.export(ws.root, target, require_ready=True, expected_revision=version)
    return True


def snapshot(ws, gpu):
    if ws.review:
        return {"stages": [], "gpu": gpu, "lock": None, "eta_seconds": None, "canary": None}
    root = ws.root
    lock = document(root, LOCK, None)
    if lock:
        lock = {**{k: lock[k] for k in ("pid", "stage", "since") if k in lock}, "holder_alive": holder_alive(lock)}
    stages, native = _portable(ws, lock)
    auxiliary = [row for row in stages if row.get("stage") in AUXILIARY_STAGES]
    stages = [row for row in stages if row.get("stage") not in AUXILIARY_STAGES]
    if not stages and local_path(root, "episode.json").is_file():
        stages = _episode(ws)
    text_action = None
    data = None
    if text_config(root):
        data = job.status(root)
        paths = receipt_paths(root)
        state = "stale" if not data["source_fresh"] else "fresh"
        complete = not any(data[k] for k in ("pending", "blocked", "rework", "open_questions"))
        export_state, export_digest, _ = _verify_text_export(root, data["source_fresh"], paths["export"])
        if export_state == "fresh":
            text_action = {"action": "download", "version": export_digest}
        elif export_state == "locked":
            text_action = {"action": "retry"}
        elif not ws.read_only and complete and data["source_fresh"] and not (lock and lock["holder_alive"]):
            text_action = {"action": "create", "version": job.export_revision(root)}
            if getattr(ws, "start", None) and (root / BIBLE_STATE).is_file():
                values = read_state(root, "translations")["translations"]
                missing = [key for key, row in values.items() if not row.get("context_consumptions")]
                if missing:
                    text_action = {"action": "review", "id": missing[0], "count": len(missing)}
    if not stages and data is not None:
        stages = [
            {"stage": "inventory", "state": state, "receipt": paths["inventory"], "done": data["entries"]},
            {"stage": "questions", "state": "partial" if data["open_questions"] else state,
             "receipt": paths["questions"], "done": data["answered_questions"],
             "total": data["answered_questions"] + data["open_questions"]},
            {"stage": "translation", "state": "partial" if data["pending"] and state == "fresh" else state,
             "receipt": paths["translations"], "done": data["translated"], "total": data["entries"]},
            {"stage": "validation", "state": state if complete else "partial"},
            {"stage": "export",
             "state": export_state,
             "receipt": paths["export"]},
        ]
    stages.extend(auxiliary)
    if native is not None:
        stages.append(native)
    lease = document(root, LEASE, None)
    if lease and holder_alive(lease):
        gpu = {**gpu, "state": "active", "owner": lease.get("owner"), "pid": lease.get("pid")}
    canary = document(root, CANARY, {}) or {}
    return {"stages": stages, "gpu": gpu, "lock": lock, "eta_seconds": None,
            "canary": canary.get("passed"), "text_export": text_action}
