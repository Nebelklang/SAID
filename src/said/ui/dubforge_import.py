"""Read embedded FilmCraft project data without running the editor or plug-ins."""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import unicodedata
from collections import Counter
from fractions import Fraction

from said.core.project import canonical_locale
from said.review.files import read_stable_bytes
from .project_storage import _directory

TICKS_PER_MS = 254016000
MAX_TAKE = 16 << 20
MAX_TOTAL = 2 << 30
MAX_MAP = 12 << 20
BRIEF_MS = 40


def _require(ok):
    if not ok:
        raise ValueError("Invalid or unsupported DubForge workspace")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _text(value, limit=16000):
    _require(isinstance(value, str) and len(value) <= limit and "\0" not in value)
    value.encode("utf-8")
    return value


def _key(value):
    _require(re.fullmatch(r"[a-zA-Z0-9._:{}-]{1,200}", _text(value, 200)))
    return value


def _span(row):
    a, b = row["startTick"], row["endTick"]
    _require(type(a) is int and type(b) is int and 0 <= a < b <= TICKS_PER_MS * 86400000)
    return (a + TICKS_PER_MS // 2) // TICKS_PER_MS, (b + TICKS_PER_MS // 2) // TICKS_PER_MS


def _guid(value):
    _require(re.fullmatch(r"\{[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}", _text(value, 38)))
    return value.upper()


def _items(raw):
    """Only direct item, take, notes and source properties have meaning."""
    stack, owners, item, track = [], {}, None, None
    tracks, item_keys, switches = set(), set(), []
    root_seen = False
    for number, line in enumerate(raw.decode("utf-8-sig").splitlines()):
        line = line.strip()
        if not line:
            continue
        fields = line.split(None, 1)
        tag, value = fields[0], fields[1] if len(fields) == 2 else ""
        if not stack:
            _require(not root_seen and tag == "<REAPER_PROJECT")
            root_seen = True
        if line == ">":
            _require(stack)
            if stack == ["REAPER_PROJECT", "TRACK", "ITEM"]:
                if "guid" in item:
                    key = (track, item["guid"])
                    _require(key not in item_keys)
                    item_keys.add(key)
                if item.get("target"):
                    _require("guid" in item)
                    owners[track, item["guid"]] = item
                item = None
            stack.pop()
        elif tag.startswith("<"):
            _require(len(stack) < 70)
            stack.append(tag[1:])
            if stack == ["REAPER_PROJECT", "TRACK"]:
                track = _guid(value.split()[0])
                _require(track not in tracks)
                tracks.add(track)
            elif stack == ["REAPER_PROJECT", "TRACK", "ITEM"]:
                item = {"notes": [], "takes": [{}], "muted": False}
            elif item and stack[3:] == ["SOURCE"]:
                take = item["takes"][-1]
                _require("kind" not in take)
                take["kind"] = value
        elif stack == ["REAPER_PROJECT", "TRACK"] and tag == "MUTESOLO":
            switches.append((track, value))
        elif item is not None:
            take = item["takes"][-1]
            scope = stack[3:]
            if not scope:
                if tag == "IGUID":
                    _require("guid" not in item)
                    item["guid"] = _guid(value)
                elif tag == "TAKE":
                    _require(value in ("", "SEL") and len(item["takes"]) < 256)
                    item["takes"].append({"selected": value == "SEL"})
                elif tag == "MUTE":
                    _require("MUTE" not in item and value.split()[0] in ("0", "1"))
                    item["MUTE"] = item["muted"] = value.split()[0] == "1"
                elif tag in ("POSITION", "LENGTH"):
                    _require(tag not in item)
                    item[tag] = _edit_seconds(value.split()[0])
                elif tag in ("SM", "LOOP", "ALLTAKES"):
                    if tag == "SM" or value.split()[0] != "0":
                        item[tag] = True
                elif tag in ("SOFFS", "PLAYRATE", "GUID"):
                    _require(tag not in take)
                    if tag == "GUID":
                        take[tag] = _guid(value)
                    else:
                        seconds = _edit_seconds(value.split()[0])
                        _require(abs(seconds) < 1_000_000)
                        take[tag] = float(seconds)
            elif scope == ["NOTES"] and line.startswith("|"):
                item["notes"].append(line[1:])
                item.setdefault("note_rows", []).append(number)
            elif scope == ["EXTI"] and tag == "gamedub_target_id":
                _require("target" not in item)
                item["target"] = _key(value)
            elif scope == ["SOURCE"] and tag == "FILE":
                _require("file" not in take)
                take["file"] = value[1:-1] if value.startswith('"') and value.endswith('"') else value
    _require(not stack and owners)
    muted = _track_state(switches)
    for (track_id, _), row in owners.items():
        row["muted"] |= muted.get(track_id, False)
    return owners


def _leaf(root, value):
    # Lexical comparison only. An absolute external drive must not even be queried.
    _require(isinstance(value, str) and 0 < len(value) <= 1024)
    name = PureWindowsPath(value)
    if name.is_absolute():
        name = name.relative_to(PureWindowsPath(str(root)))
    _require(len(name.parts) == 2 and name.parts[0].lower() == "recordings")
    leaf = name.parts[1]
    _require(name.suffix.lower() in (".wav", ".flac") and leaf.isprintable()
             and not re.search(r'[<>:"|?*]', leaf) and not name.is_reserved()
             and len(leaf) <= 255 and leaf == leaf.strip())
    return leaf


def audio(root, leaf, expected=None):
    parent = root / "Recordings"
    _directory(parent)
    path = parent / _leaf(root, "Recordings/" + leaf)
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
             and not (getattr(info, "st_file_attributes", 0) & (0x400 | 0x1000)))
    raw = read_stable_bytes(path, limit=MAX_TAKE)
    _require(raw.startswith(b"fLaC") if path.suffix.lower() == ".flac" else
             raw[:4] == b"RIFF" and raw[8:12] == b"WAVE")
    if expected is not None:
        _require(_digest(raw) == expected)
    return raw


def _recording_name(root, leaf, aliases):
    """Count spelling variants once only when both name the same local file."""
    previous = aliases.get(leaf.casefold())
    if previous is None or previous == leaf:
        return leaf
    folder = root / "Recordings"
    _directory(folder)
    try:
        left, right = (folder / previous).lstat(), (folder / leaf).lstat()
    except OSError:
        return leaf
    if (left.st_ino and os.path.samestat(left, right) and
            all(stat.S_ISREG(s.st_mode) and s.st_nlink == 1
                and not (getattr(s, "st_file_attributes", 0) & (0x400 | 0x1000))
                for s in (left, right))):
        return previous
    return leaf


def _selection(takes, all_takes):
    marked = sum(bool(t.get("selected")) for t in takes)
    identifiers = [t["GUID"] for t in takes if "GUID" in t]
    _require(marked <= 1 and len(identifiers) == len(set(identifiers)))
    has_file = any("file" in t for t in takes)
    for i, take in enumerate(takes):
        selected = take.get("selected", not marked and not i and not all_takes)
        missing = selected and "file" not in take and bool(marked or "kind" in take or has_file)
        yield i, take, selected, missing


def _recordings(root, item, bank, totals, aliases):
    takes = []
    for i, t, selected, missing in _selection(item["takes"], item.get("ALLTAKES", False)):
        if "file" not in t:
            totals["selected_missing"] += int(missing)
            continue
        try:
            leaf = _leaf(root, t["file"])
            _require(t["kind"] == ("FLAC" if leaf.lower().endswith(".flac") else "WAVE"))
            _require(t.get("GUID"))
        except (ValueError, KeyError):
            totals["outside"] += 1
            if selected:
                totals["selected_missing"] += 1
            continue
        leaf = _recording_name(root, leaf, aliases)
        if leaf not in bank:
            _require(len(bank) < 5000 and totals["bytes"] < MAX_TOTAL)
            try:
                raw = audio(root, leaf)
            except (OSError, ValueError):
                bank[leaf] = None
            else:
                totals["bytes"] += len(raw)
                _require(totals["bytes"] <= MAX_TOTAL)
                bank[leaf] = {"sha256": _digest(raw), "size": len(raw)}
        if not bank[leaf]:
            totals["missing"] += 1
            if selected:
                totals["selected_missing"] += 1
            continue
        aliases.setdefault(leaf.casefold(), leaf)
        takes.append({"name": leaf, "guid": t["GUID"], "number": i + 1, "selected": selected,
                      "offset": t.get("SOFFS", 0), "rate": t.get("PLAYRATE", 1)})
    totals["linked"] += len(takes)
    totals["voiced"] += int(bool(takes))
    totals["selected"] += sum(t["selected"] for t in takes)
    return takes


def _edit_seconds(token):
    # Bound exponent and mantissa before converting a decimal into a rational.
    _require(len(token) <= 64 and re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,2})?", token))
    return Fraction(token)


def _track_state(lines):
    """Collect track switches independently of their position among items."""
    muted = {}
    for track, value in lines:
        _require(track not in muted)
        fields = value.split()
        _require(fields and fields[0] in {"0", "1"})
        muted[track] = fields[0] == "1"
    return muted


def _time_links(entries, foreign):
    """Veto ambiguous time-only candidates on the declared project clock."""
    from said.dialogue.subtitle_alignment import align_cues

    windows = []
    for entry in entries:
        start, stop = _span(entry)
        _require(start < stop)
        windows.append(dict(start_ms=start, end_ms=stop, text=_key(entry["activityId"])))
    track = sorted((cue for cue in foreign if cue["start_ms"] < cue["end_ms"]),
                   key=lambda cue: (cue["start_ms"], cue["end_ms"], cue["id"]))
    review = align_cues(windows, track, offset_ms=0)
    return {windows[pair["source"][0]]["text"]: [track[i] for i in pair["target"]]
            for pair in review["proposals"] if len(pair["source"]) == 1}


def _overlap_context(start, end, foreign):
    """Retain the former working context without claiming a unique time pair.

    A DubForge activity can span multiple edited captions while a rolling
    transcription overlaps them. A tiny edge contact must stay visible.
    """
    overlap = [c for c in foreign if c["start_ms"] < c["end_ms"]
               and c["start_ms"] < end and start < c["end_ms"]]
    if not overlap:
        return [], None
    clean = [c for c in overlap if c["end_ms"] - c["start_ms"] >= BRIEF_MS]
    candidates = [c for c in clean if "-cue-" in c["id"]] or clean or overlap
    times = [min(end, c["end_ms"]) - max(start, c["start_ms"]) for c in candidates]
    return candidates, {"shortest_ms": min(times), "longest_ms": max(times)}


def _timeline(item, entry):
    if "POSITION" not in item or "LENGTH" not in item:
        return None
    start = item["POSITION"] * 1000
    length = item["LENGTH"] * 1000
    stop = start + length
    _require(start >= 0 and length > 0 and stop <= 86400000)
    left = start - Fraction(entry["startTick"], TICKS_PER_MS)
    right = stop - Fraction(entry["endTick"], TICKS_PER_MS)
    # Match the half-up rule used by _span; compare before rounding for display.
    return dict(start_ms=math.floor(start + Fraction(1, 2)),
                end_ms=math.floor(stop + Fraction(1, 2)), length_ms=float(item["LENGTH"]) * 1000,  # preserve legacy float serialization
                left_ms=float(round(left, 3)), right_ms=float(round(right, 3)),
                changed=max(abs(left), abs(right)) > 1,
                linear=not any(item.get(k) for k in ("LOOP", "ALLTAKES", "SM")))


def _clock(take, timeline, raw):
    """Report source coverage, never infer speech activity from file duration."""
    if not timeline or not timeline["linear"] or not 0.01 <= take["rate"] <= 100:
        return {}
    if raw.startswith(b"fLaC") and len(raw) >= 42 and raw[4] & 127 == 0 and raw[5:8] == b"\0\0\x22":
        info = int.from_bytes(raw[18:26], "big")
        rate, frames = info >> 44, info & ((1 << 36) - 1)
    elif raw.startswith(b"RIFF"):
        import io
        import wave
        try:
            with wave.open(io.BytesIO(raw)) as stream:
                rate, frames = stream.getframerate(), stream.getnframes()
        except (wave.Error, EOFError, ValueError):
            return {}
    else:
        return {}
    if not 8000 <= rate <= 192000 or not 1 <= frames <= 86400 * rate:
        return {}
    from ..dialogue.take_timing import assess_take_timing
    # SOFFS is the seek position in the source, not a delay before the cue.
    result = assess_take_timing(source_seek_s=take["offset"], rate=take["rate"],
                                frames=frames, sample_rate=rate, cut_ms=timeline["length_ms"],
                                source_bounds=True, sample_margins=True)
    source = result["source"]
    first, stop = source.pop("start_frame"), source.pop("end_frame")
    return {"frames": frames, "hz": rate, "source": source, "finding": result["finding"],
            "clip": {"first": first, "stop": stop}}


def _cut_activity(clock, raw, *, speed):
    """Measure only the removed edges adjoining a verified linear cut."""
    import io
    import sys
    import wave
    from ..dialogue.take_activity import measure_cut_activity

    finding = {"finding": clock["finding"]} if clock and "finding" in clock else {}
    if not clock or clock["frames"] > 60 * clock["hz"]:
        return {"available": False, **finding}
    frames, rate = clock["frames"], clock["hz"]
    first, stop = clock["clip"]["first"], clock["clip"]["stop"]
    if not 0 <= first < stop <= frames or (not first and stop == frames):
        return {"available": False, **finding}
    size = min(rate * 2, 262144)

    def describe_edges(result, window):
        """Keep file-start diagnostics outside the measured cut edges."""
        from struct import Struct
        from ..dialogue.take_activity import _measure

        layout = Struct("<" + "f" * result["channels"])
        for edge in (result["head"], result["tail"]):
            near = sorted(edge["edge_windows"], key=lambda w: w["ms"])
            edge["edge_hint"] = {
                "activity_ms": [w["ms"] for w in near if w["measurement"]
                                and w["measurement"]["signal"] == "activity"],
                "impulse_ms": [w["ms"] for w in near if w["measurement"]
                               and any(c["impulse_like"] for c in w["measurement"]["channels"])],
                "partial_ms": [w["ms"] for w in near if w["coverage"] == "partial"],
                "short_ms": [w["ms"] for w in near
                             if 0 < w["available_frames"] < w["target_frames"]],
            }

        # A long excluded prefix may start well before the contiguous edge scan.
        # Probe up to 100 ms on the file clock, disjoint from that scan.
        edge = result["head"]
        gap = edge["unobserved_frames"]
        if gap:
            count = min(gap, rate // 10)
            try:
                probe = window(0, count)
                sample = _measure(probe["pcm"], 0, count, layout, rate, False)
            except (ValueError, EOFError, OSError, RuntimeError, wave.Error, OverflowError):
                # An optional seek failure must not discard the verified cut windows.
                edge["origin_probe"] = {"available": False}
            else:
                edge["origin_probe"] = {
                    "available": True, "start_frame": 0, "end_frame": count,
                    "unchecked_between_frames": gap - count, "measurement": sample,
                }

    def edges(channels, read):
        _require(1 <= channels <= 2)

        def window(a, b):
            if a == b:
                return None
            pcm = read(a, b - a)
            _require(len(pcm) == (b - a) * channels * 4)
            return {"start_frame": a, "pcm": pcm}

        head = window(max(0, first - size), first)
        tail = window(stop, min(frames, stop + size))
        result = measure_cut_activity(
            {"start_frame": first, "end_frame": stop}, frames=frames, sample_rate=rate, channels=channels,
            head=head, tail=tail, edge_rate=speed, fine_edges=True)
        describe_edges(result, window)
        return {"available": True, **finding, **result}

    try:
        if raw.startswith(b"RIFF"):
            with wave.open(io.BytesIO(raw)) as stream:
                _require(stream.getframerate() == rate and stream.getnframes() == frames)
                if stream.getsampwidth() == 2:
                    from ..review.audio import _pcm16_to_float32
                    def pcm16(offset, count):
                        stream.setpos(offset)
                        return _pcm16_to_float32(stream.readframes(count))
                    return edges(stream.getnchannels(), pcm16)

        # The optional audio dependency works on memory only. Avoid loading
        # an entire long file or another recording selected by a path.
        import soundfile as sf
        with sf.SoundFile(io.BytesIO(raw)) as source:
            _require(source.format in {"WAV", "WAVEX", "FLAC"} and source.frames == frames and source.samplerate == rate)

            def read(offset, count):
                _require(source.seek(offset) == offset)
                samples = source.buffer_read(count, dtype="float32")
                if sys.byteorder == "little":
                    return bytes(samples)
                import array
                values = array.array("f")
                values.frombytes(samples)
                values.byteswap()
                return values.tobytes()

            return edges(source.channels, read)
    except ImportError:
        return {"available": False, "reason": "audio_extra", **finding}
    except (ValueError, EOFError, OSError, RuntimeError, wave.Error, OverflowError):
        return {"available": False, **finding}


def _matches_map(info, digest):
    if _digest(encode(info)) == digest:
        return True
    # Old maps did not label non-unique captions. Only strip derived
    # annotations. All IDs, takes, texts and source hashes must still match.
    legacy = {**info, "summary": dict(info["summary"]),
              "activities": {k: dict(v) for k, v in info["activities"].items()}}
    if legacy["summary"].pop("overlap_only", None):
        legacy["summary"].pop("edge_overlap", None)
        for row in legacy["activities"].values():
            row.pop("time_context", None)
        if _digest(encode(legacy)) == digest:
            return True
    # The first draft did not carry the separate cut clock.
    legacy["schema"] = "said.dubforge.v1"
    for name in ("time_differences", "muted_items"):
        legacy["summary"].pop(name, None)
    for row in legacy["activities"].values():
        row.pop("timeline", None)
    return _digest(encode(legacy)) == digest


def _content_lines(text):
    """Keep joiners in real dialogue, exclude standalone speaker and format markers."""
    for part in text.splitlines():
        line = part.strip().removeprefix(">>").strip()
        if any(unicodedata.category(char)[0] in "LNPS" for char in line):
            yield line


def _context(matches):
    # Collapse adjacent rolling captions for the proposed working line only.
    # Both original subtitle lanes remain intact in the local record.
    text, previous = [], ""
    for cue in matches:
        for line in _content_lines(cue["text"]):
            if line != previous:
                text.append(line)
                previous = line
    return "\n".join(text)


def _parse(root, raw):
    _require(isinstance(raw, bytes) and len(raw) <= 16 << 20)
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    doc = data["document"]
    _require(type(data["schema_version"]) is int and type(doc["schema_version"]) is int)
    _require(data["format"] == "filmcraft.project" and data["schema_version"] == 11
             and doc["kind"] == "dubforge.rppWorkspace" and doc["schema_version"] == 1)
    payload = doc["payload"]
    workspace_bytes = base64.b64decode(payload["rppBytesBase64"], validate=True)
    _require(_digest(workspace_bytes) == payload["rppSha256"].lower())
    meta = payload["metadata"]
    _require(meta["schemaVersion"] == 4 and len(meta["languageLanes"]) == 1)
    target = canonical_locale(meta["languageLanes"][0]["language"])
    languages = {canonical_locale(entry["language"]) for entry in meta["subtitleLanes"]}
    _require(len(languages) == 2 and target in languages)
    source, = languages - {target}
    owners = _items(workspace_bytes)
    roles = {_key(r["roleId"]): _text(r["name"], 128) for r in meta["projectRoles"]["roles"]}
    _require(len(roles) == len(meta["projectRoles"]["roles"]))
    cues = {}
    for c in meta["cues"]:
        key, lang = _key(c["id"]), canonical_locale(c["language"])
        _require(key not in cues and lang in languages)
        start, end = _span(c)
        cues[key] = dict(id=key, language=lang, text=_text(c["text"]), start_ms=start, end_ms=end,
                         start_tick=c["startTick"], end_tick=c["endTick"])
    foreign = [c for c in cues.values() if c["language"] == source and any(_content_lines(c["text"]))]
    source_keys = {c["id"] for c in foreign}
    native = [c for c in cues.values() if c["language"] == target]
    bindings = meta["activityBindings"]
    _require(foreign and native and 1 <= len(bindings) <= 5000 and len(cues) <= 15000
             and len(bindings) * len(foreign) <= 8_000_000)
    rows, mapping, records, bank, used = [], {}, {}, {}, set()
    totals = dict(outside=0, missing=0, selected_missing=0, linked=0, voiced=0, selected=0,
                  bytes=0, unresolved=0, by_time=0, by_id=0, source_cues=len(cues)-len(native),
                  target_cues=len(native), source=source, target=target, activities=len(bindings))
    # File order is revision order. Show dialogue in timeline order.
    ordered = sorted(bindings, key=lambda x: x["startTick"])
    aliases = {}
    links = _time_links(ordered, foreign)
    role_counts = Counter(roles.values())
    for entry in ordered:
        key = _key(entry["activityId"])
        owner = entry["owner"]
        _require(owner["cueId"] == key and key not in records)
        item = owners.get((_guid(owner["trackGuid"]), _guid(owner["itemIguid"])))
        start, end = _span(entry)
        _require(start < end)
        ids = entry["sourceCueIds"]
        _require(isinstance(ids, list) and len(ids) <= 512 and len(set(ids)) == len(ids))
        known = [cues[k] for k in ids if k in cues]
        de = [c for c in known if c["language"] == target]
        used.update(c["id"] for c in de)
        original = [c for c in known if c["id"] in source_keys]
        context = None
        if original:
            totals["by_id"] += 1
            method = "id"
            original.sort(key=lambda c: c["start_ms"])
        else:
            method = "time"
            # Never reinterpret a missing explicit reference. A clean time
            # pair and editable context are distinct, both still unapproved.
            if len(known) == len(ids):
                original = links.get(key, [])
                if not original:
                    original, context = _overlap_context(start, end, foreign)
                totals["by_time"] += bool(original)
            original.sort(key=lambda c: (c["start_tick"], c["end_tick"], c["id"]))
        proposal = _context(original)
        if not item or item.get("target") != key:
            totals["unresolved"] += 1
            item = {"notes": [], "takes": [], "muted": False}
        notes = "\n".join(item["notes"]).strip()
        if not any(_content_lines(notes)):
            notes = ""
        translated = notes or _context(de)
        speaker = roles.get(entry["roleId"], "")
        record = {"takes": _recordings(root, item, bank, totals, aliases), "muted": item["muted"],
                  "speaker": speaker, "method": method, "start_ms": start, "end_ms": end,
                  "source_ids": [c["id"] for c in original], "translation_ids": [c["id"] for c in de],
                  "translation": "notes" if notes else "subtitle", "working_text": translated}
        if context:
            record["time_context"] = context
            totals["overlap_only"] = totals.get("overlap_only", 0) + 1
            if context["shortest_ms"] < BRIEF_MS:
                totals["edge_overlap"] = totals.get("edge_overlap", 0) + 1
        if len(known) != len(ids):
            record["incomplete_links"] = True
        if speaker and role_counts[speaker] > 1:
            record["role_id"] = entry["roleId"]
        record["timeline"] = _timeline(item, entry)
        records[key] = record
        if not proposal:
            totals["unassigned"] = totals.get("unassigned", 0) + 1
            continue
        _text(proposal)
        _text(translated)
        if translated:
            mapping[key] = translated
        rows.append(dict(id=key, speaker=speaker, text=proposal, start_ms=start, end_ms=end))
    _require(rows and mapping)
    totals["files"] = sum(bool(v) for v in bank.values())
    totals["unbound_cues"] = sum(c["id"] not in used for c in native)
    totals["time_differences"] = sum(bool(v["timeline"] and v["timeline"]["changed"]) for v in records.values())
    totals["muted_items"] = sum(v["muted"] for v in records.values())
    result = dict(schema="said.dubforge.v2", summary=totals, cues=list(cues.values()),
                  recordings={k: v for k,v in bank.items() if v}, activities=records)
    _require(len(encode(result)) <= MAX_MAP)
    return encode(rows), mapping, result


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def parse(root, raw):
    try:
        return _parse(root, raw)
    except (AttributeError, IndexError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        raise ValueError("Invalid workspace") from exc


def export_notes(root, original, record, normalized, translations, locale):
    """Update bound timeline notes only. Preserve binary data, cue tracks and origin pins."""
    _require(_digest(original) == record["sha256"])
    source, mapping, info = parse(root, original)
    _require(source == normalized and info["summary"]["target"] == locale
             and _matches_map(info, record["map_sha256"]))
    _require({row["id"] for row in json.loads(source)} == set(translations))
    doc = json.loads(original, object_pairs_hook=_unique)
    payload = doc["document"]["payload"]
    raw = base64.b64decode(payload["rppBytesBase64"], validate=True)
    old = raw.decode("utf-8").splitlines(keepends=True)
    replacements = {}
    owners = _items(raw)
    for entry in payload["metadata"]["activityBindings"]:
        key, owner = entry["activityId"], entry["owner"]
        if key not in translations or translations[key] == mapping.get(key):
            continue
        item = owners.get((_guid(owner["trackGuid"]), _guid(owner["itemIguid"])))
        _require(item and item.get("target") == key and item.get("note_rows"))
        indices = item["note_rows"]
        start, stop = indices[0], indices[-1] + 1
        _require(indices == list(range(start, stop)) and start not in replacements)
        line = old[start]
        tab = line[:line.index("|")]
        ending = "\r\n" if line.endswith("\r\n") else "\n"
        _require(not tab.strip() and line.endswith(ending))
        text = _text(translations[key])
        _require(text.strip() and all(c.isprintable() or c in "\t\n" for c in text))
        # Prefix every line so text cannot introduce any project control records.
        replacements[start] = stop, [tab + "|" + part + ending for part in text.split("\n")]
    if not replacements:
        return original
    for start, (stop, lines) in sorted(replacements.items(), reverse=True):
        old[start:stop] = lines
    revised = "".join(old).encode("utf-8")
    fields = {"rppBytesBase64": base64.b64encode(revised).decode("ascii"),
              "rppSha256": _digest(revised)}
    result = original
    for key, value in fields.items():
        literal = json.dumps(payload[key]).encode("ascii")
        _require(result.count(literal) == 1)
        result = result.replace(literal, json.dumps(value).encode("ascii"))
        payload[key] = value
    _require(len(result) <= 16 << 20 and json.loads(result, object_pairs_hook=_unique) == doc)
    # A second full read also detects a changed recording during the export.
    after, accepted, updated = parse(root, result)
    _require(after == normalized and all(accepted.get(k) == v for k, v in translations.items()))
    for key in translations:
        info["activities"][key]["working_text"] = translations[key]
    _require(updated == info)
    return result


def _map(projects, ws):
    folder = ws.root.parent
    entry = projects.dubforge.get(ws.id)
    if entry is None or folder.parent not in getattr(projects, "library_roots", (projects.root,)) or projects.workspaces.get(ws.id) is not ws:
        raise ValueError("Not a managed import")
    _directory(folder)
    path = folder / "dubforge.json"
    st = path.lstat()
    _require(stat.S_ISREG(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400)
    raw = read_stable_bytes(path, limit=MAX_MAP)
    _require(_digest(raw) == entry["map_sha256"])
    return json.loads(raw)


def group_context(projects, ws, question, remaining):
    """Describe only the linked dialogue, without reopening the original or any take."""
    from said.core.provenance import hash_json

    try:
        records = _map(projects, ws)["activities"]
        variants = {}
        for index, candidate in enumerate(question["candidates"]):
            for key in candidate["ids"]:
                _require(key not in variants)
                variants[key] = index
        entries = []
        for key in remaining:
            record = records[key]
            method = record["method"]
            if record.get("incomplete_links"):
                method = "incomplete"
            elif "time_context" in record:
                method = "edge" if record["time_context"]["longest_ms"] < BRIEF_MS else "overlap"
            entries.append({"id": key, "speaker": record["speaker"], "role": record.get("role_id"),
                            "start_ms": record["start_ms"], "end_ms": record["end_ms"],
                            "variant": variants.get(key), "match": method, "takes": len(record["takes"])})
        pin = projects.dubforge[ws.id]["map_sha256"]
        return {"entries": entries, "review": hash_json([pin, remaining, question["candidates"]])}
    except (OSError, KeyError, TypeError, ValueError):
        return {"unavailable": True}


def _origin(projects, ws):
    path, pin = projects.originals[ws.root.parent]
    _require(os.path.samestat(pin, _directory(path)))
    return path


def _cue_index(info):
    uses = Counter(cue for item in info["activities"].values()
                   for field in ("source_ids", "translation_ids") for cue in item[field])
    counts = Counter()
    by_id = {}
    for cue in info["cues"]:
        counts[cue["language"]] += 1
        by_id[cue["id"]] = cue, counts[cue["language"]]
    return by_id, uses


def _cue_status(record, index):
    by_id, uses = index
    source = record["source_ids"]
    target = record["translation_ids"]
    translated = _context([by_id[k][0] for k in target])
    return {"source": len(source), "target": len(target),
            "shared": sum(uses[k] > 1 for k in source + target),
            "different": bool(target and record["translation"] == "notes"
                              and record["working_text"] != translated)}


def _compare_notes(info, key, index):
    """Compare only the saved import, independently of any active editor draft."""
    from said.dialogue.take_clues import suggest_take_text
    from .bible_labels import compare_subtitle

    current = info["activities"][key]
    target = current["translation_ids"]
    if current["translation"] != "notes" or not target:
        return None
    by_id, uses = index
    note = current["working_text"]
    raw = [by_id[k][0]["text"] for k in target]
    if len(note) > 4096 or sum(map(len, raw)) + len(raw) - 1 > 4096:
        return {"issue":"limit"}
    locale = info["summary"]["target"]
    caption = "\n".join(raw)
    result = {"note":note, "caption":caption, "numbers":[by_id[k][1] for k in target],
              "comparison":compare_subtitle(note, caption, locale=locale)}
    if current.get("incomplete_links"):
        return {**result, "issue":"changed_scope"}
    if any(uses[k] != 1 for k in target):
        return {**result, "issue":"shared"}
    if "time_context" in current and current["time_context"]["longest_ms"] < BRIEF_MS:
        return {**result, "issue":"edge_contact"}
    if not any(_content_lines(note)) or any(not any(_content_lines(word)) for word in raw):
        return {**result, "issue":"empty"}
    def row(ident, section):
        return dict(id=ident, start_ms=section["start_ms"], end_ms=section["end_ms"],
                    text=section["working_text"], locale=locale)

    dialogue = row(key, current)
    # Check the whole time window, including captions omitted from the explicit link.
    track = [dict(id=cue["id"], text=cue["text"], start_ms=cue["start_ms"], end_ms=cue["end_ms"], locale=locale)
             for cue in info["cues"] if cue["language"] == locale
             and cue["start_ms"] < dialogue["end_ms"] and cue["end_ms"] > dialogue["start_ms"]]
    if set(c["id"] for c in track) != set(target):
        return {**result, "issue":"changed_scope"}
    if len(track) > 8:
        return {**result, "issue":"cue_limit"}
    peers = [row(other, section) for other, section in info["activities"].items()
             if other != key and any(c["start_ms"] < section["end_ms"] and
                                     c["end_ms"] > section["start_ms"] for c in track)]
    try:
        report = suggest_take_text(dialogue, track, other_dialogues=peers)
    except ValueError:
        return {**result, "issue":"empty"}
    proposal = report["proposal"]
    if not proposal or proposal["cue_ids"] != target or proposal["text"] != caption:
        return {**result, "issue":report["issue"] or "changed_scope"}
    result["suggested"] = True
    return result


def _linked_occurrences(info, cue, offset):
    """Show every use of a subtitle in timeline order, without changing editor state."""
    from said.dialogue.take_clues import suggest_shared_cue

    language = cue["language"]
    field = "translation_ids" if language == info["summary"]["target"] else "source_ids"
    references = [(key, record) for key, record in info["activities"].items()
                  if cue["id"] in record[field]]
    # The pinned map already preserves the editor order, including simultaneous starts.
    _require(offset == 0 or offset < len(references))
    result = {"total": len(references), "items": []}
    partitions = {}
    if field == "translation_ids" and 2 <= len(references) <= 4:
        # Never invent a speaker for a subtitle. Use imported notes only.
        speakers = {(row["speaker"], row.get("role_id")) for _, row in references}
        if len(speakers) != 1 or not all(name for name, _ in speakers):
            result["issue"] = "speaker"
        elif any(row.get("incomplete_links") for _, row in references):
            result["issue"] = "changed_scope"
        elif not all(row["translation"] == "notes" for _, row in references):
            result["issue"] = "missing_notes"
        else:
            ids = {key for key, _ in references}
            overlap = any(key not in ids and row["start_ms"] < cue["end_ms"] and
                          row["end_ms"] > cue["start_ms"] for key, row in info["activities"].items())
            if overlap:
                result["issue"] = "competing_dialogue"
            else:
                rows = [{"id": key, "text": row["working_text"], "start_ms": row["start_ms"],
                         "end_ms": row["end_ms"], "cue_ids": row[field]} for key, row in references]
                try:
                    comparison = suggest_shared_cue(cue, rows)
                except ValueError:
                    result["issue"] = "no_evidence"
                else:
                    if comparison["proposal"]:
                        partitions = {part["dialogue_id"]: part["cue_range"]
                                      for part in comparison["proposal"]["parts"]}
                    else:
                        result["issue"] = comparison["issue"]
    for key, row in references[offset:offset+10]:
        item = {"id": key, **{k: row[k] for k in ("start_ms", "end_ms", "method", "speaker", "translation", "working_text")}}
        if key in partitions:
            item["range"] = partitions[key]
        result["items"].append(item)
    return result


def _subtitle_page(info, data):
    common = {"workspace", "action", "offset"}
    offset = data["offset"]
    _require(type(offset) is int and offset >= 0)
    by_id, uses = _cue_index(info)
    if set(data) == common | {"language", "number"}:
        _require(type(data["number"]) is int and data["number"] > 0)
        match = next((cue for cue, n in by_id.values()
                      if n == data["number"] and cue["language"] == data["language"]), None)
        _require(match is not None)
        return _linked_occurrences(info, match, offset)
    if set(data) == common | {"id"}:
        record = info["activities"][data["id"]]
        keys = record["source_ids"] + record["translation_ids"]
    else:
        _require(set(data) - {"unlinked"} == common | {"language"})
        _require(type(data.get("unlinked", False)) is bool)
        lane = data["language"]
        _require(lane in (info["summary"]["target"], info["summary"]["source"]))
        keys = [k for k, (cue, _) in by_id.items() if cue["language"] == lane
                and (not data.get("unlinked") or not uses[k])]
    _require(offset == 0 or offset < len(keys))
    rows = []
    for key in keys[offset:offset+25]:
        cue, number = by_id[key]
        rows.append({"number": number, "language": cue["language"], "uses": uses[key],
                     **{k: cue[k] for k in ("start_ms", "end_ms", "text")}})
    return {"items": rows, "total": len(keys)}


RECORDING_FILTERS = ("conflict", "timing", "muted", "no_audio", "time", "shared", "no_caption")


def _review_rows(info):
    index = _cue_index(info)
    cues = {}
    groups = {name: set() for name in RECORDING_FILTERS}
    for key, record in info["activities"].items():
        status = cues[key] = _cue_status(record, index)
        flags = {"conflict": status["different"], "shared": status["shared"],
                 "timing": (record.get("timeline") or {}).get("changed"),
                 "time": record["method"] == "time", "muted": record["muted"],
                 "no_audio": not record["takes"], "no_caption": not status["target"]}
        for name, present in flags.items():
            if present:
                groups[name].add(key)
    return cues, groups, index


def recording_view(projects, ws):
    """Read the pinned map once for filtering and presentation. No access to recordings."""
    if not projects or ws.id not in getattr(projects, "dubforge", {}):
        return None
    try:
        info = _map(projects, ws)
    except (ValueError, KeyError, OSError):
        return {"summary": {"unavailable": True}}
    try:
        _origin(projects, ws)
        linked = True
    except (ValueError, KeyError, OSError):
        linked = False
    cues, groups, index = _review_rows(info)
    summary = {**info["summary"], "connected": linked,
               "review": {name: len(members) for name, members in groups.items()}}
    return {"summary": summary, "records": info["activities"], "groups": groups, "cues": cues,
            "info": info, "index": index}


def enrich(view, page):
    if view is None:
        return
    page["voice_import"] = view["summary"]
    if "records" not in view:
        return
    for item in page["items"]:
        record = view["records"].get(item["id"])
        if not record:
            continue
        item["voice"] = {
            k: record[k] for k in ("speaker", "method", "start_ms", "end_ms", "muted", "translation")
        }
        item["voice"]["timeline"] = record.get("timeline")
        if "time_context" in record:
            item["voice"]["time_context"] = record["time_context"]
        item["voice"]["cues"] = view["cues"][item["id"]]
        if item["voice"]["cues"]["different"]:
            item["voice"]["change"] = _compare_notes(view["info"], item["id"], view["index"])
        item["voice"]["variants"] = [
            {k: t[k] for k in ("number", "selected", "rate", "offset", "guid")}
            for t in record["takes"]
        ]


def _reconnect(projects, ws, data):
    from .disc_session import choose, confirm_folder
    from ..core.model_setup import _local_path
    chosen = confirm_folder(data["path"]) if "path" in data else choose("folder")
    if not chosen:
        return False
    folder = Path(_local_path(chosen))
    ident = _directory(folder)
    record = projects.dubforge[ws.id]
    name = record["source"]
    _require(isinstance(name, str) and PureWindowsPath(name).name == name and ":" not in name
             and name.lower().endswith(".fcproj"))
    path = folder / name
    st = path.lstat()
    _require(stat.S_ISREG(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400)
    _require(_digest(read_stable_bytes(path, limit=16 << 20)) == record["sha256"])
    _require(os.path.samestat(_directory(folder), ident))
    projects.originals[ws.root.parent] = (folder, ident)
    return True


def handle(handler, data):
    server = handler.server
    projects = server.browser_projects
    key = data.get("workspace")
    ws = server.workspaces.get(key) if isinstance(key, str) else None
    if (not ws or not projects or ws.read_only or projects.read_only or server.retiring.is_set()
            or key not in projects.dubforge or not server.disc or not server.disc.picker):
        handler.deny()
        return
    try:
        action = data["action"]
        info = _map(projects, ws)
        if action == "connect" and set(data) - {"path"} == {"workspace", "action"}:
            return handler.json({"connected": _reconnect(projects, ws, data)})
        if action == "subtitles":
            return handler.json(_subtitle_page(info, data))
        _require(action in ("audio", "cut_activity") and set(data) == {"workspace", "action", "id", "guid"})
        record = info["activities"][data["id"]]
        take, = [v for v in record["takes"] if v["guid"] == data["guid"]]
        name = take["name"]
        source = _origin(projects, ws)
        raw = audio(source, name, info["recordings"][name]["sha256"])
        _require(not server.retiring.is_set() and _origin(projects, ws) == source)
        clock = _clock(take, record.get("timeline"), raw)
        if action == "cut_activity":
            result = _cut_activity(clock, raw, speed=take["rate"])
            _require(not server.retiring.is_set() and _origin(projects, ws) == source)
            return handler.json(result)
        handler.reply(raw, "audio/flac" if name.lower().endswith(".flac") else "audio/wav",
                      headers={"X-SAID-Source-Clock": encode(clock).decode("ascii")})
    except (KeyError, OSError, TypeError, ValueError, RecursionError):
        handler.json({"error": "voice_source_unavailable"}, 409)
