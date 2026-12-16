"""One dialogue line index per game install: string-table lines with audio evidence and compiled Ink script lines."""
import hashlib
from pathlib import Path
import re
from collections import Counter, defaultdict

from said.dialogue import ink
from said.game import adapters, evidence, languages, spoken

SCHEMA = "said.game.lines.v1"
MAX_TEXT = 16 * 1024 * 1024
SKIP_EXTENSIONS = (".sp", ".xml", ".csv", ".cfg", ".ini", ".str")
INK_KINDS = {"line", "narration", "choice_text"}
TOP_SPEAKERS = 8
CLIP_PROVIDER = "voice_clip_inventory"
UNREAD_MIN_FILES = 20
DIALOGUE_FOLDERS = ("dialogue", "dialogues", "dialog", "dialogs")
LANGUAGE_SLOT = re.compile(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?")


def _direction(record):
    """A speakerless line written entirely in angle brackets is a stage direction, not speech."""
    text = record["text"].strip()
    inner = text[1:-1]
    if record["speaker"] is not None or not (text.startswith("<") and text.endswith(">")) or "<" in inner or ">" in inner:
        return False
    if not any(char.isalpha() or char.isspace() for char in inner) or not inner.split():
        return False
    return inner.split()[0].lstrip("/").lower() not in spoken.TAGS


def _slot(name):
    return (0, int(name), name) if name.isdigit() else (1, 0, name)


def _line_id(table, reference):
    return hashlib.sha256(("table\0" + table + "\0" + reference).encode("utf-8")).hexdigest()[:32]


def _table_line(scene, table, entry, row, detail):
    texts = {name: entry["texts"][name] for name in sorted(entry["texts"], key=_slot)}
    first = next(iter(texts), None)
    return {"id": _line_id(table, entry["reference"]), "scene": scene, "section": None, "order": entry["index"],
            "kind": "subtitle" if "start" in entry else "line", "speaker": None, "speaker_source": None, "text": texts[first] if first else "",
            "texts": texts, "tags": [], "voiced": False, "audio": [], "ambiguous": False, "category": None,
            "text_source": "table", "source": {"kind": "string_table", "asset": row, "detail": detail}, "status": "candidate"}


def _tongue(tongues, asset):
    """The language a voice folder is named after, kept apart from the text-based assignment."""
    return {"folder_language": tongues[asset]} if asset in tongues else {}


def _string_table_lines(result, tables):
    scenes, branches, speakers, tongues = {}, {}, defaultdict(set), {}
    for claim in result["claims"]:
        if claim["kind"] == "scene":
            scenes[(claim["asset"], claim["evidence"]["source"], claim["evidence"]["detail"])] = claim["value"]["scene"]
        elif claim["kind"] == "variant":
            branches[claim["asset"]] = claim["value"]["branch"]
            if claim["value"].get("language"):
                tongues[claim["asset"]] = claim["value"]["language"]
        elif claim["kind"] == "speaker" and claim["value"].get("speaker"):
            speakers[claim["asset"]].add(claim["value"]["speaker"])
    found = {}
    for claim in result["claims"]:
        if claim["kind"] != "line" or claim["provider"] == CLIP_PROVIDER:
            continue
        value, source = claim["value"], claim["evidence"]
        key = (value["table"], value["reference"])
        if key not in found:
            scene = scenes.get((claim["asset"], source["source"], source["detail"]), value["table"].lower())
            found[key] = _table_line(scene, value["table"], value, source["source"], source["detail"])
            found[key]["_audio"] = set()
        line = found[key]
        line["_audio"].add(claim["asset"])
        line["ambiguous"] = line["ambiguous"] or bool(value.get("ambiguous"))
    for row, table in tables:  # entries without any audio keep their place: partially voiced games
        scene = table["description"] or table["table"].lower()
        folders = str(row.get("member") or row.get("path") or "").lower().split("/")[:-1]
        voice = table["table"].rsplit("/", 1)[-1] if folders and folders[-1] in DIALOGUE_FOLDERS and table.get("format") else None
        for entry in table["entries"]:
            key = (table["table"], entry["reference"])
            if key not in found:
                detail = "REFERENCE " + entry["reference"] + " in " + table["table"] + " index " + str(entry["index"])
                found[key] = _table_line(scene, table["table"], entry, row["id"], detail)
                found[key]["_audio"] = set()
                if voice:  # one file per character in a dialogue folder: the file name is who speaks
                    found[key]["speaker"], found[key]["speaker_source"] = voice, "table"
            elif table.get("format"):  # another file of the same table (one file per language) adds its slots
                line = found[key]
                for slot, text in entry["texts"].items():
                    line["texts"].setdefault(slot, text)
                line["texts"] = {name: line["texts"][name] for name in sorted(line["texts"], key=_slot)}
                line["text"] = line["texts"][next(iter(line["texts"]))]
    out = []
    for line in found.values():
        audio = line.pop("_audio")
        line["audio"] = sorted(({"asset": asset, "branch": branches.get(asset), **_tongue(tongues, asset)}
                                for asset in audio),
                               key=lambda item: (item["branch"] or "", item["asset"]))
        line["voiced"] = bool(audio)
        names = {name for asset in audio for name in speakers.get(asset, ())}
        if audio and all(speakers.get(asset) for asset in audio) and len(names) == 1:
            line["speaker"], line["speaker_source"] = next(iter(names)), "directory"
        out.append(line)
    return out


def _natural(text):
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"(\d+)", text.lower()) if part]


def _clip_lines(result):
    """Voice clips that no text claim explains: one line per clip, parallel language branches share a line."""
    tied = {claim["asset"] for claim in result["claims"] if claim["kind"] == "line" and claim["provider"] != CLIP_PROVIDER}
    branches, names, sources, tongues = {}, defaultdict(set), {}, {}
    for claim in result["claims"]:
        if claim["kind"] == "variant":
            branches[claim["asset"]] = claim["value"]["branch"]
            if claim["value"].get("language"):
                tongues[claim["asset"]] = claim["value"]["language"]
        elif claim["kind"] == "speaker" and claim["provider"] == CLIP_PROVIDER and claim["value"].get("speaker"):
            names[claim["asset"]].add(claim["value"]["speaker"])
            sources[claim["asset"]] = claim["value"].get("source") or "directory"
    groups = {}
    for claim in result["claims"]:
        if claim["kind"] != "line" or claim["provider"] != CLIP_PROVIDER or claim["asset"] in tied:
            continue
        value = claim["value"]
        group = groups.setdefault((value["table"], value["key"]), {"reference": value["reference"], "assets": set(),
                                                                   "detail": claim["evidence"]["detail"]})
        group["assets"].add(claim["asset"])
    out = []
    for (table, key), group in groups.items():
        audio = sorted(({"asset": asset, "branch": branches.get(asset), **_tongue(tongues, asset)}
                        for asset in group["assets"]),
                       key=lambda item: (item["branch"] or "", item["asset"]))
        speakers = {name for asset in group["assets"] for name in names.get(asset, ())}
        named = all(names.get(asset) for asset in group["assets"]) and len(speakers) == 1
        out.append({"id": hashlib.sha256(("clip\0" + table + "\0" + key).encode("utf-8")).hexdigest()[:32],
                    "scene": table, "section": None, "order": group["reference"], "kind": "clip",
                    "speaker": next(iter(speakers)) if named else None,
                    "speaker_source": sources[audio[0]["asset"]] if named else None, "text": "", "texts": None,
                    "tags": [], "voiced": True, "audio": audio, "ambiguous": False, "category": "dialogue",
                    "text_source": "missing",
                    "source": {"kind": "voice_clip", "asset": audio[0]["asset"], "detail": group["detail"]},
                    "status": "candidate"})
    position = defaultdict(int)
    for line in sorted(out, key=lambda row: (row["scene"], _natural(row["order"]), row["id"])):
        line["order"] = position[line["scene"]]
        position[line["scene"]] += 1
    return out


def _loose_ink(root, row):
    """Whether a loose text file starts like a compiled Ink story; only its first bytes are read."""
    try:
        with open(Path(root) / row["path"], "rb") as stream:
            head = stream.read(256)
    except OSError:
        return False
    return b'"inkVersion"' in head and head.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"{")


def _ink_lines(root, assets, options, skip):
    lines, sources, incomplete = [], [], False
    for row in assets:
        size = row.get("chars", row.get("bytes", 0))
        if (row["kind"] != "text" or row["id"] in skip or row["name"].lower().endswith(SKIP_EXTENSIONS)
                or size >= MAX_TEXT or size < 30):
            continue
        if row.get("adapter") == "files" and not _loose_ink(root, row):
            continue  # a folder can hold thousands of plain text files; reading each in full would take minutes
        try:
            text = adapters.read_text(root, row["id"], record=row, **options)
        except ValueError:
            incomplete = True
            continue
        head = text.lstrip("\ufeff \t\r\n")
        if not head.startswith("{") or '"inkVersion"' not in head[:200]:
            continue
        entry = {"kind": "ink", "asset": row["id"], "name": row["name"], "lines": 0}
        try:
            records = ink.parse(text)["records"]
        except ValueError:
            entry["notes"] = {"unparsable": 1}
            sources.append(entry)
            continue
        positions = Counter()
        for record in records:
            if record["kind"] not in INK_KINDS:
                continue
            direction = _direction(record)
            order = positions[record["knot"]]
            positions[record["knot"]] += 1
            lines.append({"id": "ink-" + record["id"], "scene": record["knot"], "section": record["stitch"],
                          "order": order, "kind": "direction" if direction else record["kind"], "speaker": record["speaker"],
                          "speaker_source": "script" if record["speaker"] is not None else None,
                          "text": record["text"], "texts": None, "tags": list(record["tags"]), "voiced": False,
                          "category": "direction" if direction else "dialogue", "text_source": "script",
                          "audio": [], "ambiguous": False, "status": "candidate",
                          "source": {"kind": "ink", "asset": row["id"], "detail": record["path"] + "#" + str(record["index"])}})
            entry["lines"] += 1
        sources.append(entry)
    return lines, sources, incomplete


def _languages(lines):
    """Name the language of every text slot and audio branch where the files themselves show it."""
    slots, plain = defaultdict(list), []
    for row in lines:
        if row["texts"] is None and row.get("text_source") != "missing":
            plain.append(row["text"])
        for slot, text in (row["texts"] or {}).items():
            slots[slot].append(text)
    # A slot named by a language code keeps that name; the other slots are named by what their text looks like.
    named = {slot for slot in slots if slot in languages.NAMES or LANGUAGE_SLOT.fullmatch(slot)}
    found = {slot: slot if slot in named else languages.detect(texts) for slot, texts in slots.items()}
    guessed = [found[slot] for slot in found if slot not in named and found[slot]]
    for slot in found:
        if slot not in named and found[slot] and (guessed.count(found[slot]) > 1 or found[slot] in named):
            found[slot] = None  # two slots that look alike, or a guess that repeats a named slot: do not trust it
    rows = [{"slot": slot, "language": found[slot], "lines": len(slots[slot])} for slot in sorted(slots, key=_slot)]
    if plain:
        rows.append({"slot": None, "language": languages.detect(plain), "lines": len(plain)})
    branches = {clip["branch"] for row in lines for clip in row["audio"] if clip["branch"]}
    spoken = languages.assign(branches, [row["language"] for row in rows])
    for row in lines:
        for clip in row["audio"]:
            clip["language"] = spoken.get(clip["branch"]) or clip.get("folder_language")
            clip.pop("folder_language", None)
    return rows


def index(root, *, max_cost=2, max_files=adapters.DEFAULT_MAX_FILES, auto_install=None):
    side = {}
    result = evidence.collect(root, max_cost=max_cost, max_files=max_files, auto_install=auto_install, _side=side)
    by_id = {row["id"]: row for row in side["assets"]}
    options = {"max_files": max_files, "auto_install": auto_install}
    lines = _string_table_lines(result, side["tables"])
    table_assets = {row["id"] for row, _ in side["tables"]}
    script, ink_sources, incomplete = _ink_lines(root, side["assets"], options, table_assets)
    lines.extend(script)
    lines.extend(_clip_lines(result))
    lines.sort(key=lambda row: (row["scene"], row["order"], row["id"]))
    if len({row["id"] for row in lines}) != len(lines):
        raise ValueError("Ambiguous line id")
    counts = Counter(row["source"]["asset"] for row in lines if row["source"]["kind"] == "string_table")
    sources = [{"kind": "string_table", "asset": asset, "name": by_id[asset]["name"], "lines": count}
               for asset, count in counts.items()]
    sources.extend(ink_sources)
    sources.sort(key=lambda row: (row["kind"], row["name"], row["asset"]))
    language_rows = _languages(lines)
    scene_rows, speaker_rows = {}, {}
    table_lines = Counter(row["scene"] for row in lines if row["source"]["kind"] == "string_table")
    table_voiced = Counter(row["scene"] for row in lines if row["source"]["kind"] == "string_table" and row["voiced"])
    table_named = any(row["speaker_source"] == "table" for row in lines)
    for row in lines:
        if row["source"]["kind"] == "string_table" and table_voiced:
            # In a voiced game, tables with hardly any audio hold menus and system text.
            spoken = row["voiced"] or table_voiced[row["scene"]] * 4 >= table_lines[row["scene"]]
            row["category"] = "dialogue" if spoken else "interface"
        elif row["source"]["kind"] == "string_table" and table_named:
            # No voice at all, but some tables are one character's dialogue file: those are spoken, the rest is not.
            row["category"] = "dialogue" if row["speaker_source"] == "table" else "interface"
        scene = scene_rows.setdefault(row["scene"], {"scene": row["scene"], "lines": 0, "voiced": 0, "_speakers": Counter(),
                                                     "_categories": Counter()})
        scene["_categories"][row["category"]] += 1
        scene["lines"] += 1
        scene["voiced"] += row["voiced"]
        if row["speaker"] is not None:
            scene["_speakers"][row["speaker"]] += 1
            speaker = speaker_rows.setdefault(row["speaker"], {"speaker": row["speaker"], "lines": 0, "voiced": 0})
            speaker["lines"] += 1
            speaker["voiced"] += row["voiced"]
    scenes = []
    for name in sorted(scene_rows):
        scene = scene_rows[name]
        top = sorted(scene.pop("_speakers").items(), key=lambda item: (-item[1], item[0]))[:TOP_SPEAKERS]
        scene["speakers"] = [{"speaker": speaker, "lines": count} for speaker, count in top]
        scene["category"] = max(scene.pop("_categories").items(), key=lambda item: (item[1], str(item[0])))[0]
        scenes.append(scene)
    voiced = sum(1 for row in lines if row["voiced"])
    unread = side.get("unread", [])
    unseen = not side["assets"] and side.get("files_seen", 0) > UNREAD_MIN_FILES
    records = {row["id"]: row for row in side["assets"]}
    for row in lines:
        for clip in row["audio"]:
            if records.get(clip["asset"], {}).get("playable") is False:
                clip["playable"] = False  # listed, but not a format a browser can play
    return {"schema": SCHEMA, "complete": bool(result["complete"]) and not incomplete and not unread and not unseen,
            "unread": unread, "missing_readers": side.get("missing_readers", []),
            "truncated": side.get("truncated"), "sources": sources,
            "languages": language_rows, "scenes": scenes, "speakers": sorted(speaker_rows.values(), key=lambda row: (-row["lines"], row["speaker"])),
            "totals": {"lines": len(lines), "voiced": voiced, "unvoiced": len(lines) - voiced,
                       "without_text": sum(1 for row in lines if row["text_source"] == "missing"),
                       "ambiguous": sum(1 for row in lines if row["ambiguous"]),
                       "dialogue": sum(1 for row in lines if row["category"] == "dialogue"),
                       "interface": sum(1 for row in lines if row["category"] == "interface"),
                       "direction": sum(1 for row in lines if row["category"] == "direction")},
            "lines": lines, "_assets": {row["id"]: row for row in side["assets"]}}


def public(document):
    """A shallow copy of a lines document without its in-process keys (those starting with an underscore)."""
    return {key: value for key, value in document.items() if not key.startswith("_")}


def page(document, *, scene=None, speaker=None, voiced=None, category=None, after=None, limit=200):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("Limit must be between 1 and 1000")
    rows = [row for row in document["lines"]
            if (scene is None or row["scene"] == scene) and (speaker is None or row["speaker"] == speaker)
            and (voiced is None or row["voiced"] is bool(voiced))
            and (category is None or row["category"] == category)]
    start = 0
    if after is not None:
        position = next((number for number, row in enumerate(rows) if row["id"] == after), None)
        if position is None:
            raise ValueError("Unknown cursor")
        start = position + 1
    chosen = rows[start:start + limit]
    more = start + limit < len(rows)
    return {"lines": chosen, "next": chosen[-1]["id"] if more and chosen else None, "matched": len(rows)}
