"""Strict, read-only projections of existing findings for the listening view."""
import hashlib
import json
import math
import re


ASR_SCHEMA = "gamedubbingpipeline.tts-asr-qc-receipt.v1"
MIX_SCHEMA = "said.review.mix.v1"
WORDING_STATUSES = {"passed", "uncertain", "rejected"}


def _asr_finding(receipt, audio):
    if (not isinstance(receipt, dict) or receipt.get("schema") != ASR_SCHEMA
            or receipt.get("production_eligible") is not False or not isinstance(receipt.get("items"), list)):
        return None
    matches = [item for item in receipt["items"] if isinstance(item, dict)
               and item.get("audio_sha256") == audio["file_sha256"]]
    if len(matches) != 1:
        return None
    item = matches[0]
    if item.get("pronunciation_review_status") != "blocked_human_listening":
        return None
    canonical = {key: value for key, value in receipt.items() if key not in {"schema", "receipt_id"}}
    try:
        stored = json.dumps(
            canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except ValueError:
        return None
    receipt_id = "tts-asr-qc-" + hashlib.sha256(stored).hexdigest()
    if receipt.get("receipt_id") != receipt_id:
        return None
    return {"schema": ASR_SCHEMA, "receipt_id": receipt_id, "status": "blocked_human_listening"}


def _lab_wording(report, _audio):
    if not isinstance(report, dict):
        return None
    status = report.get("status")
    if not isinstance(status, str) or status not in WORDING_STATUSES:
        return None
    recognizers = report.get("recognizers", [])
    if (not isinstance(recognizers, list) or len(recognizers) > 2
            or any(not isinstance(vote, str) or vote not in WORDING_STATUSES for vote in recognizers)):
        return None
    return {"source": "lab_wording", "status": status, "recognizers": recognizers}


def _slot_finding(report, audio):
    if (not isinstance(report, dict) or report.get("guide_samples") != audio["frames"]
            or report.get("guide_sample_rate") != audio["sample_rate"]
            or audio["channels"] != 1):
        return None
    projected, limit = report.get("projected_codec_frames"), report.get("codec_frame_limit")
    if type(projected) is not int or type(limit) is not int or projected <= 0 or limit < 0:
        return None
    status = "over_slot" if projected > limit else "fits"
    if report.get("status") != status:
        return None
    return {"source": "guide_slot_geometry", "status": status,
            "projected_codec_frames": projected, "codec_frame_limit": limit}


def _mix_finding(receipt, audio):
    if not isinstance(receipt, dict) or receipt.get("schema") != MIX_SCHEMA:
        return None
    inputs, changed = receipt.get("inputs"), receipt.get("changed_frames")
    tracks = {"original_mix", "original_dialogue", "localized_mix", "replacement_dialogue"}
    if (not isinstance(inputs, dict) or inputs.keys() != tracks
            or any(not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                   for digest in inputs.values())
            or inputs["localized_mix"] != audio["sha256"]
            or any(type(receipt.get(key)) is not int or receipt[key] != audio[key]
                   for key in ("sample_rate", "channels", "frames"))
            or receipt.get("channel_mask") != (audio.get("channel_mask") or None)
            or type(changed) is not int or not 0 <= changed <= audio["frames"]
            or type(receipt.get("ok")) is not bool or type(receipt.get("protected_signal_present")) is not bool):
        return None
    first = receipt.get("first_changed_frame")
    difference = receipt.get("max_absolute_difference")
    if type(difference) not in (int, float) or not 0 <= difference < math.inf:
        return None
    if changed:
        if type(first) is not int or not 0 <= first <= audio["frames"] - changed or not difference:
            return None
    elif first is not None or difference:
        return None

    scope = receipt.get("evidence_scope", "protected_pcm_residual")
    if scope == "protected_pcm_residual":
        if "dialogue_outside_scope_bit_equal" in receipt:
            return None
        outside_equal = True
    elif scope == "protected_pcm_residual_and_dialogue_scope":
        outside_equal = receipt.get("dialogue_outside_scope_bit_equal")
        if type(outside_equal) is not bool:
            return None
    else:
        return None
    if receipt["ok"] != (receipt["protected_signal_present"] and changed == 0 and outside_equal):
        return None
    return {"schema": MIX_SCHEMA, "evidence_scope": scope, "ok": receipt["ok"], "changed_frames": changed,
            "protected_signal_present": receipt["protected_signal_present"]}


def project_findings(findings, audio):
    if not isinstance(findings, dict):
        return {}
    projectors = {
        "tts_asr_qc": ("pronunciation", _asr_finding),
        "lab_wording": ("wording", _lab_wording),
        "guide_slot_geometry": ("slot", _slot_finding),
        "mix": ("mix", _mix_finding),
    }
    projected = {}
    for key, value in findings.items():
        if key in projectors:
            subject, project = projectors[key]
            finding = project(value, audio)
            if finding is not None:
                projected[subject] = finding
    return projected
