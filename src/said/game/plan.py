"""Dubbing plan: what a dub into a target language needs, line by line, grouped into chapters (scenes).

Everything here is a candidate derived from the scan of the lines document; nothing is produced or written.
"""
import re

from said.game.spoken import plain

SCHEMA = "said.game.plan.v1"
MODES = ("auto", "replace", "complete", "new")
ACTIONS = ("keep", "produce")
TARGET = re.compile(r"[a-z]{2,3}(-[A-Za-z]{2})?")
COUNTERS = ("keep", "produce", "voice_to_voice", "text_to_speech", "needs_translation", "needs_transcription", "new_asset", "without_voice")


def _rows(document):
    return [row for row in document.get("languages") or [] if row.get("language")]


def _text(line, slot):
    texts = line.get("texts")
    if slot is None:
        return line["text"] if texts is None else None
    return texts.get(slot) if texts else None


def _resolve(mode, considered, target):
    if mode != "auto":
        return mode
    if not any(line["audio"] for line in considered):
        return "new"
    return "complete" if any(clip.get("language") == target for line in considered for clip in line["audio"]) else "replace"


def build(document, *, target, mode="auto", cast=None, include_interface=False, story=None):
    if not isinstance(target, str) or not TARGET.fullmatch(target):
        raise ValueError("Target must be a language code such as de or pt-BR")
    if mode not in MODES:
        raise ValueError("Mode must be one of " + ", ".join(MODES))
    rows = _rows(document)
    source = next((row for row in rows if row["language"] != target), None)
    target_row = next((row for row in rows if row["language"] == target), None)
    source_language = source["language"] if source else None
    lines = document["lines"]
    skipped_direction = sum(1 for line in lines if line.get("category") == "direction")
    considered = [line for line in lines if line.get("category") != "direction"
                  and (include_interface or line.get("category") != "interface")]
    resolved = _resolve(mode, considered, target)
    voices = None if cast is None else {row["speaker"]: row for row in cast.get("speakers", [])}
    items = []
    for line in considered:
        clips = line["audio"]
        target_audio = [clip for clip in clips if clip.get("language") == target]
        origin = next((clip for clip in clips if source_language is not None and clip.get("language") == source_language), None) \
            or next((clip for clip in clips if clip.get("language") != target), None)
        keep = resolved == "complete" and bool(target_audio)
        text_source = _text(line, source["slot"]) if source else None
        text_target = _text(line, target_row["slot"]) if target_row else None
        voice = status = None
        if voices is not None and line["speaker"] is not None:
            found = voices.get(line["speaker"])
            voice = found["candidates"][0]["model"] if found and found["candidates"] else None
            status = found["status"] if found else "none"
        items.append({
            "line": line["id"], "scene": line["scene"], "order": line["order"], "speaker": line["speaker"],
            "action": "keep" if keep else "produce",
            "method": None if keep else "voice_to_voice" if origin else "text_to_speech",
            "delivery": "existing_asset" if target_audio else "sibling_asset" if clips else "new_asset",
            "source_audio": origin["asset"] if origin else None,
            "replaces": target_audio[0]["asset"] if target_audio else None,
            "text_source": text_source if text_source else line["text"],
            "text_target": text_target or None,
            "speech_source": plain(text_source if text_source else line["text"]),
            "speech_target": plain(text_target) if text_target else None,
            "needs_translation": not text_target,
            "needs_transcription": line.get("text_source") == "missing",
            "voice": voice, "voice_status": status})
    scene_order = [row["scene"] for row in document.get("scenes") or []]
    present = {item["scene"] for item in items}
    names = [name for name in scene_order if name in present]
    names += [name for name in dict.fromkeys(item["scene"] for item in items) if name not in names]
    placed = {}
    if story is not None:  # a matched story outline (said.game.outline): its chapters lead, in story order
        for row in story["chapters"]:
            for position, scene in enumerate(row["scenes"]):
                name = scene["scene"] if isinstance(scene, dict) else scene
                placed[name] = {"index": row["index"], "title": row["title"], "position": position}
        found = [name for name in names if name in placed]
        found.sort(key=lambda name: (placed[name]["index"], placed[name]["position"]))
        names = found + [name for name in names if name not in placed]
    chapters = []
    for name in names:
        part = [item for item in items if item["scene"] == name]
        chapter = {"chapter": name, "lines": len(part), **_count(part, voices is not None),
                   "speakers": len({item["speaker"] for item in part if item["speaker"] is not None})}
        if story is not None:
            chapter["story"] = {"index": placed[name]["index"], "title": placed[name]["title"]} if name in placed else None
        chapters.append(chapter)
    totals = {"chapters": len(chapters), "lines": len(items), "considered": len(items),
              **({"story_chapters": sum(1 for row in chapters if row["story"]),
                  "without_story": sum(1 for row in chapters if not row["story"])} if story is not None else {}),
              "skipped_interface": len(lines) - len(considered) - skipped_direction,
              "skipped_direction": skipped_direction, **_count(items, voices is not None),
              "speakers_without_voice": sorted({item["speaker"] for item in items if item["action"] == "produce"
                                                and item["speaker"] is not None and voices is not None and item["voice"] is None})}
    return {"schema": SCHEMA, "target": target, "mode": resolved, "mode_source": "auto" if mode == "auto" else "requested",
            "source_language": source_language, "chapters": chapters, "totals": totals, "items": items}


def _count(items, with_cast):
    produce = [item for item in items if item["action"] == "produce"]
    return {"keep": len(items) - len(produce), "produce": len(produce),
            "voice_to_voice": sum(1 for item in produce if item["method"] == "voice_to_voice"),
            "text_to_speech": sum(1 for item in produce if item["method"] == "text_to_speech"),
            "needs_translation": sum(1 for item in items if item["needs_translation"]),
            "needs_transcription": sum(1 for item in items if item["needs_transcription"]),
            "new_asset": sum(1 for item in items if item["delivery"] == "new_asset"),
            "without_voice": sum(1 for item in produce if item["voice"] is None) if with_cast else 0}


def page(plan, *, chapter=None, action=None, after=None, limit=200):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("Limit must be between 1 and 1000")
    if action is not None and action not in ACTIONS:
        raise ValueError("Action must be keep or produce")
    rows = [item for item in plan["items"]
            if (chapter is None or item["scene"] == chapter) and (action is None or item["action"] == action)]
    start = 0
    if after is not None:
        position = next((number for number, item in enumerate(rows) if item["line"] == after), None)
        if position is None:
            raise ValueError("Unknown cursor")
        start = position + 1
    chosen = rows[start:start + limit]
    more = start + limit < len(rows)
    return {"items": chosen, "next": chosen[-1]["line"] if more and chosen else None, "matched": len(rows)}
