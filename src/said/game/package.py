"""Work package for one chapter of a dub: source clips, texts and delivery targets, written outside the game folder."""
import hashlib
import json
from pathlib import Path
import re

from said.game import adapters

SCHEMA = "said.game.package.v1"
SAFE_ID = re.compile(r"[A-Za-z0-9_.-]+")
GIB = 1024 ** 3
MAX_BYTES = 2 * GIB
MAX_CLIP = 32 * 1024 * 1024


def _unresolved(reason):
    return {"kind": "unresolved", "reason": reason}


def _deliver(item, clips, by_asset, target_branch):
    if item["delivery"] == "new_asset":
        return _unresolved("needs_inject_adapter")
    if item["delivery"] == "existing_asset":
        record = by_asset.get(item["replaces"])
        if record is None or "member" not in record or record.get("adapter") in {"files","telltale"}:
            return _unresolved("adapter")
        return {"kind": "replace_member", "container": record["container"], "member": record["member"]}
    record = by_asset.get(item["source_audio"])
    if record is None or "member" not in record or record.get("adapter") in {"files","telltale"}:
        return _unresolved("adapter")
    if record.get("adapter") in {"godot", "unrealpak"}:
        return _unresolved("needs_inject_adapter")
    branch = clips.get(item["source_audio"])
    parts = record["member"].split("/")
    if target_branch is None or branch not in parts:
        return _unresolved("no_target_branch")
    parts[parts.index(branch)] = target_branch
    return {"kind": "add_member", "member": "/".join(parts)}


def export(root, lines_document, plan_document, out, *, chapter=None, max_bytes=MAX_BYTES, max_clip=MAX_CLIP,
           auto_install=None):
    base = Path(root).resolve()
    target = Path(out).resolve()
    if target == base or target.is_relative_to(base):
        raise ValueError("Output must be outside the game folder")
    if target.exists():
        raise ValueError("Output folder already exists")
    if not target.parent.is_dir():
        raise ValueError("Parent of the output folder does not exist")
    rows = plan_document["items"]
    if chapter is not None and not any(item["scene"] == chapter for item in rows):
        raise ValueError("Unknown chapter")
    chosen = [item for item in rows if item["action"] == "produce" and (chapter is None or item["scene"] == chapter)]
    if not chosen:
        raise ValueError("Nothing to produce in the selection")
    if any(not SAFE_ID.fullmatch(item["line"]) for item in chosen):
        raise ValueError("Unsafe line id")
    language = plan_document["target"]
    clips = {clip["asset"]: clip["branch"] for line in lines_document["lines"] for clip in line["audio"]}
    target_branch = next((clip["branch"] for line in lines_document["lines"] for clip in line["audio"]
                          if clip.get("language") == language), None)
    known = lines_document.get("_assets")
    if known is None:
        known = {record["id"]: record for record in adapters.assets(root, kinds=("audio",), auto_install=auto_install)["assets"]}
    by_asset = {key: record for key, record in known.items() if record["kind"] == "audio"}
    target.mkdir()
    (target / "source").mkdir()
    (target / "takes").mkdir()
    written, entries = 0, []
    for item in chosen:
        source = None
        if item["source_audio"]:
            source = {"asset": item["source_audio"], "unavailable": "adapter"}
            try:
                data, name = adapters.read_bytes(root, item["source_audio"], max_bytes=max_clip, auto_install=auto_install,
                                              record=by_asset.get(item["source_audio"]))
            except ValueError as error:
                if "not available" not in str(error):
                    raise
            else:
                if written + len(data) > max_bytes:
                    raise ValueError("Size limit exceeded after %d bytes written to %s" % (written, out))
                suffix = name[name.rfind("."):].lower() if "." in name else ""
                file = "source/" + item["line"] + suffix
                (target / file).write_bytes(data)
                written += len(data)
                source = {"file": file, "asset": item["source_audio"], "bytes": len(data),
                          "sha256": hashlib.sha256(data).hexdigest()}
        entries.append({"line": item["line"], "scene": item["scene"], "order": item["order"], "speaker": item["speaker"],
                        "method": item["method"], "voice": item["voice"], "text_source": item["text_source"],
                        "text_target": item["text_target"], "speech_source": item["speech_source"],
                        "speech_target": item["speech_target"], "needs_translation": item["needs_translation"],
                        "source": source, "deliver": _deliver(item, clips, by_asset, target_branch),
                        "take": "takes/" + item["line"] + ".wav"})
        # A translation can replace a different language than the reference.
        # Bind the baseline to the *target* and never infer it from the source.
        if entries[-1]["deliver"]["kind"] == "replace_member":
            record = by_asset[item["replaces"]]
            if record.get("adapter") == "godot":
                entries[-1].update(godot_base=record["base_sha256"], target_sha256=record["target_sha256"])
            if record.get("adapter") == "unrealpak":
                entries[-1]["unreal_base"] = record["unreal_base"]
            if (record.get("adapter") in {"zip", "unrealpak"} and record.get("playable", True)
                    and record.get("bytes", max_clip + 1) <= max_clip):
                original, _ = adapters.read_bytes(root, item["replaces"], max_bytes=max_clip, record=record)
                entries[-1]["target_sha256"] = hashlib.sha256(original).hexdigest()
    kinds = [entry["deliver"]["kind"] for entry in entries]
    totals = {"items": len(entries), "with_source": sum(1 for entry in entries if entry["source"] and "file" in entry["source"]),
              "source_bytes": written, "voice_to_voice": sum(1 for entry in entries if entry["method"] == "voice_to_voice"),
              "text_to_speech": sum(1 for entry in entries if entry["method"] == "text_to_speech"),
              "needs_translation": sum(1 for entry in entries if entry["needs_translation"]),
              "deliverable": sum(1 for kind in kinds if kind != "unresolved"), "unresolved": kinds.count("unresolved")}
    document = {"schema": SCHEMA, "target": language, "mode": plan_document["mode"], "chapter": chapter,
                "game": {"name": base.name}, "takes_dir": "takes", "items": entries, "totals": totals}
    rows_by_chapter = plan_document.get("chapters") or []
    if any("story" in row for row in rows_by_chapter):  # an outline was given to the plan
        found = next((row.get("story") for row in rows_by_chapter if row.get("chapter") == chapter), None)
        document["story"] = {"index": found["index"], "title": found["title"]} if found else None
    (target / "package.json").write_bytes((json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))
    return {**totals, "out": str(out)}
