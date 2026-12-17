"""Evidence providers that attach candidate claims (line, scene, variant) to audio assets, cheapest evidence first."""
import json
import re
import sys
from collections import defaultdict
from importlib.metadata import entry_points
from pathlib import Path, PurePosixPath

from said.game import adapters, languages, striped, tables

PLUGIN_GROUP = "said.game_evidence"
SCHEMA = "said.game.evidence.v1"
FIELDS = ("id", "title", "cost", "needs", "run")
CLAIM_KINDS = ("line", "scene", "variant", "speaker")
MIN_MEMBERS = 50
MIN_OVERLAP = 0.6
SPEECH = {"voice", "voices", "vo", "vox", "dialog", "dialogue", "dialogs", "speech", "vocal", "vocalization",
          "vocalisation", "conversation", "conversations", "cv"}
NON_SPEECH = {"music", "mus", "bgm", "sfx", "fx", "ambient", "ambience", "amb", "ui", "menu", "foley", "stinger", "jingle"}
GENERIC = {"line", "lines", "clip", "clips", "audio", "sound", "sounds", "file", "take", "track", "sample"}
MIN_SPEAKER_CLIPS = 3
RUNTIME_FOLDERS = {"mono", "monobleedingedge", "managed", "plugins", "il2cpp_data", "_commonredist", "redist",
                   "redistributables", "runtimes", "node_modules", "crashpad", "dotnet", "jre", "python"}
MAX_GENERIC_FILE = 4 * 1024 * 1024
MAX_GENERIC_TABLES = 4000  # files; one game can ship a file per character and language
MAX_GENERIC_TEXT = 64 * 1024 * 1024
GENERIC_EXTENSIONS = tuple(extension for extension in tables.EXTENSIONS if extension != ".sp")
LANGUAGE_NAMES = {name for names in languages.NAMES.values() for name in names}


def _stem(name):
    return PurePosixPath(name.replace("\\", "/")).stem.lower()


def _valid(row):
    return (isinstance(row, dict) and all(key in row for key in FIELDS)
            and isinstance(row["id"], str) and row["id"] and isinstance(row["title"], str)
            and isinstance(row["cost"], int) and not isinstance(row["cost"], bool) and 1 <= row["cost"] <= 5
            and isinstance(row["needs"], (list, tuple)) and set(row["needs"]) <= set(adapters.KINDS)
            and callable(row["run"]))


class Context:
    """What a provider may see: asset records and cached, counted text reads; never the absolute root."""

    def __init__(self, root, assets, root_name, cache, options):
        self._root, self._options, self._cache = root, options, cache
        self.assets = assets
        self.by_id = {row["id"]: row for row in assets}
        self.root_name = root_name
        self.text_reads = 0
        self.notes = {}
        self.memo = cache.setdefault("memo", {})

    def read_text(self, asset_id):
        texts = self._cache.setdefault("texts", {})
        if asset_id not in texts:
            self.text_reads += 1
            row = self.by_id.get(asset_id)
            if row is not None and row.get("adapter") == "files" and row.get("kind") == "text":
                texts[asset_id] = adapters.read_loose_text(self._root, row)
            else:
                texts[asset_id] = adapters.read_text(self._root, asset_id, record=row, **self._options)
        return texts[asset_id]

    def note(self, name):
        self.notes[name] = self.notes.get(name, 0) + 1


def _branches(context):
    """Parallel directory groups: asset id -> family, group label, branch, relative key and path."""
    if "branches" in context.memo:
        return context.memo["branches"]
    levels = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for row in context.assets:
        member = row.get("member")
        if row["kind"] != "audio" or not member:
            continue
        parts = member.replace("\\", "/").split("/")
        family = str(PurePosixPath(row["container"]).parent)
        for depth in range(len(parts) - 1):
            parent = "/".join(parts[:depth])
            relative = "/".join(parts[depth + 1:])
            relative = relative[:relative.rfind(".")] if "." in parts[-1] else relative
            levels[(family, parent)][parts[depth]][relative.lower()].append((row["id"], relative))
    assigned = {}
    for (family, parent) in sorted(levels, key=lambda key: (key[1].count("/") if key[1] else -1, key)):
        children = {name: keys for name, keys in levels[(family, parent)].items()
                    if sum(len(items) for items in keys.values()) >= MIN_MEMBERS}
        names = sorted(children)
        link = {name: name for name in names}

        def find(name):
            while link[name] != name:
                link[name] = link[link[name]]
                name = link[name]
            return name
        for position, first in enumerate(names):
            for second in names[position + 1:]:
                small, large = sorted((children[first], children[second]), key=len)
                if sum(1 for key in small if key in large) >= MIN_OVERLAP * len(small):
                    link[find(first)] = find(second)
        groups = defaultdict(list)
        for name in names:
            groups[find(name)].append(name)
        for members in groups.values():
            if len(members) < 2:
                continue
            members.sort()
            label = (parent + "/" if parent else "") + "{" + "|".join(members) + "}"
            for name in members:
                for key, items in children[name].items():
                    for asset_id, relative in items:
                        assigned.setdefault(asset_id, {"family": family, "group": label, "branch": name,
                                                       "key": key, "relative": relative})
    context.memo["branches"] = assigned
    context.memo["branch_index"] = index = defaultdict(list)
    for asset_id, info in assigned.items():
        index[(info["family"], info["group"], info["key"])].append((info["branch"], asset_id))
    return assigned


def parallel_tree_variants(context):
    assigned = _branches(context)
    index = context.memo["branch_index"]
    for asset_id, info in sorted(assigned.items()):
        others = sorted(other for branch, other in index[(info["family"], info["group"], info["key"])]
                        if branch != info["branch"])
        yield {"asset": asset_id, "kind": "variant",
               "value": {"group": info["group"], "branch": info["branch"], "relative": info["relative"],
                         "counterparts": others},
               "evidence": {"source": context.by_id[asset_id]["member"],
                            "detail": "parallel directories " + info["group"]}}


def _tokens(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def _language_segment(name, branch):
    low = name.lower()
    return low == (branch or "").lower() or low in LANGUAGE_NAMES or bool(re.fullmatch(r"[a-z]{2,3}([-_][a-z]{2,4})?", low))


def _name_speaker(tokens):
    """Speaker token from a clip file name: <digits>_cv_<speaker>_<digits>, vo_<speaker>_<digits> or <speaker>_<digits>."""
    words = [token for token in tokens if token.isalpha() and len(token) >= 2]
    marks = [number for number, token in enumerate(tokens) if token in SPEECH]
    if marks:
        after = [token for token in tokens[marks[0] + 1:] if token.isalpha() and len(token) >= 2 and token not in GENERIC]
        return (after[0], "marker") if after else (None, None)
    if len(tokens) >= 2 and tokens[-1].isdigit() and len(words) == len(tokens) - 1 and words and words[0] not in GENERIC:
        return "_".join(words), "name"
    return None, None


def _wwise_clip(row, language, root_name):
    """A voice clip candidate for media whose Wwise language is not SFX; the language comes from the sound bank info."""
    member = row["member"]
    parts = member.replace("\\", "/").split("/")
    low = language.lower()
    if parts[0].lower() == low:
        parts = parts[1:]
    directories, stem = parts[:-1], parts[-1][:parts[-1].rfind(".")] if "." in parts[-1] else parts[-1]
    if row.get("adapter") == "wwise":
        table = PurePosixPath(row["container"]).stem
    else:
        below = [number for number, part in enumerate(directories) if part.lower() == low]
        table = directories[below[0] + 1] if below and below[0] + 1 < len(directories) else directories[0] if directories else root_name
    kept = [part for part in directories if part.lower() != low]
    code = next((code for token in _tokens(language) for code, names in languages.NAMES.items() if token in names), None)
    return {"row": row, "table": table, "rule": "Wwise language " + language + " marks dialogue", "stem": stem,
            "key": "/".join(kept + [stem]).lower(), "dir": None, "name": _name_speaker(_tokens(stem)),
            "language": (language, code), "marker": "wwise"}


def voice_clip_inventory(context):
    """Audio files whose path marks speech and not music or effects; each is a candidate line without text."""
    assigned = _branches(context)
    clips = []
    for row in context.assets:
        member = row.get("member")
        if row["kind"] != "audio" or not member:
            continue
        if row.get("adapter")=="telltale" and type(row.get("resource_id")) is int:
            resource=str(row["resource_id"])
            yield {"asset":row["id"],"kind":"line","evidence":{"source":member,"detail":"Telltale numeric voice resource candidate"},
                   "value":{"table":"Telltale resources","reference":resource,"key":"telltale:"+resource,"clip":True}}
            continue
        wwise = row.get("wwise_language")
        if isinstance(wwise, str) and wwise:
            if wwise.lower() != "sfx":
                clips.append(_wwise_clip(row, wwise, context.root_name))
            continue
        parts = member.replace("\\", "/").split("/")
        directories, stem = parts[:-1], parts[-1][:parts[-1].rfind(".")] if "." in parts[-1] else parts[-1]
        name_tokens = _tokens(stem)
        if any(set(_tokens(part)) & NON_SPEECH for part in parts[:-1]) or set(name_tokens) & NON_SPEECH:
            continue
        marked = [number for number, part in enumerate(directories) if set(_tokens(part)) & SPEECH]
        if marked:
            number = marked[-1]
            table, rule = directories[number], "directory segment " + directories[number] + " marks speech"
        elif set(name_tokens) & SPEECH:
            table = directories[-1] if directories else context.root_name
            rule = "file name token " + sorted(set(name_tokens) & SPEECH)[0] + " marks speech"
            number = None
        else:
            continue
        info = assigned.get(row["id"])
        # A speaker folder holds its clips directly; deeper layouts name the speaker in the file instead.
        below = directories[number + 1] if number is not None and number + 2 == len(directories) else None
        if below is not None and _language_segment(below, info["branch"] if info else None):
            below = None
        language = None
        if number is not None and number + 1 < len(directories):
            # Level layout (marker, language, level, clip): the parent folder is the scene, not a speaker.
            if number + 2 < len(directories):
                table = directories[-1]
                rule = "directory segment " + directories[-1] + " below speech marker " + directories[number]
            if info is None and tables.TOKENS.get(directories[number + 1].lower()):
                language = (directories[number + 1], tables.TOKENS[directories[number + 1].lower()])
        key = (info["group"] + "|" + info["key"]) if info else member.lower()[:member.rfind(".")] if "." in parts[-1] else member.lower()
        clips.append({"row": row, "table": table, "rule": rule, "stem": stem, "key": key,
                      "dir": below.lower() if below else None, "name": _name_speaker(name_tokens),
                      "language": language, "marker": directories[number] if number is not None else None})
    by_dir = defaultdict(int)
    by_name = defaultdict(int)
    for clip in clips:
        if clip["dir"]:
            by_dir[clip["dir"]] += 1
        if clip["name"][0]:
            by_name[clip["name"][0]] += 1
    for clip in clips:
        row = clip["row"]
        evidence = {"source": row["member"], "detail": clip["rule"]}
        yield {"asset": row["id"], "kind": "line", "evidence": evidence,
               "value": {"table": clip["table"], "reference": clip["stem"], "key": clip["key"], "clip": True}}
        if clip["language"]:
            branch, code = clip["language"]
            yield {"asset": row["id"], "kind": "variant", "evidence": evidence,
                   "value": {"group": clip["marker"], "branch": branch, "relative": clip["stem"], "counterparts": [],
                             "language": code}}
        if clip["dir"] and by_dir[clip["dir"]] >= MIN_SPEAKER_CLIPS:
            yield {"asset": row["id"], "kind": "speaker", "value": {"speaker": clip["dir"], "source": "directory"},
                   "evidence": {"source": row["member"], "detail": "path segment " + clip["dir"] + " below " + clip["table"]}}
        elif clip["name"][0] and by_name[clip["name"][0]] >= MIN_SPEAKER_CLIPS:
            yield {"asset": row["id"], "kind": "speaker", "value": {"speaker": clip["name"][0], "source": "file_name"},
                   "evidence": {"source": row["member"],
                                "detail": "file name token " + clip["name"][0] + " on " + str(by_name[clip["name"][0]]) + " clips"}}


def _table_versions(found):
    """Collapse copies of one table shipped in several containers (base pack plus patch pack).

    Copies merge when every language slot they share carries the same text; a differing slot keeps
    them apart so the entry stays ambiguous instead of silently preferring one container.
    """
    merged = {}
    for row, table, entry in found:
        key = table["table"].casefold()
        if key not in merged:
            merged[key] = [[row, table, dict(entry, texts=dict(entry["texts"])), 1]]
            continue
        for slot in merged[key]:
            texts = slot[2]["texts"]
            if all(texts[name] == text for name, text in entry["texts"].items() if name in texts):
                texts.update(entry["texts"])
                slot[3] += 1
                break
        else:
            merged[key].append([row, table, dict(entry, texts=dict(entry["texts"])), 1])
    return [tuple(slot) for key in sorted(merged) for slot in merged[key]]


def branch_subdirectory(context):
    """Speaker hint: the first directory below the language branch, e.g. sound/chars/<speaker>/line.mp3."""
    for asset_id, info in sorted(_branches(context).items()):
        segments = info["relative"].split("/")
        if len(segments) > 1 and segments[0]:
            yield {"asset": asset_id, "kind": "speaker",
                   "value": {"speaker": segments[0].lower(), "source": "directory"},
                   "evidence": {"source": context.by_id[asset_id]["member"],
                                "detail": "path segment " + segments[0] + " below branch " + info["branch"]}}


def parsed_tables(context):
    """String tables of the install as (asset record, parsed table), parsed once per collection."""
    if "tables" not in context.memo:
        found = context.memo["tables"] = []
        generic = read = 0
        for row in context.assets:
            if row["kind"] != "text":
                continue
            low = row["name"].lower()
            if low.endswith(".sp"):
                try:
                    found.append((row, striped.parse(context.read_text(row["id"]))))
                except ValueError:
                    context.note("unparsable_tables")
                continue
            if not low.endswith(GENERIC_EXTENSIONS):
                continue
            folders = {part.lower() for part in str(row.get("member") or row.get("path") or "").split("/")[:-1]}
            if folders & RUNTIME_FOLDERS:  # engine runtimes and redistributables carry their own config and help text
                context.note("runtime_text_skipped")
                continue
            if low.endswith(".ini") and "config" in folders:  # program settings, not something anybody says
                context.note("settings_text_skipped")
                continue
            size = row.get("chars", row.get("bytes", 0))
            if size > MAX_GENERIC_FILE:
                context.note("generic_tables_skipped")
                continue
            if generic >= MAX_GENERIC_TABLES or read + size > MAX_GENERIC_TEXT:
                context.note("generic_tables_skipped")
                context.notes["generic_text_budget_reached"] = 1
                continue
            read += size
            try:
                table = tables.parse(row.get("table_name") or row.get("member") or row["name"], context.read_text(row["id"]))
            except ValueError:
                context.note("unparsable_tables")
                continue
            if table is not None:
                generic += 1
                found.append((row, table))
    return context.memo["tables"]


def text_table_reference(context):
    assigned = _branches(context)
    audio = defaultdict(lambda: defaultdict(list))
    for row in context.assets:
        if row["kind"] == "audio":
            info = assigned.get(row["id"])
            language = (info["family"], info["group"], info["branch"]) if info else ("",)
            audio[_stem(row["name"])][language].append(row["id"])
    sightings = defaultdict(list)
    for row, table in parsed_tables(context):
        for entry in table["entries"]:
            reference = entry["reference"].casefold()
            if reference in audio:
                sightings[reference].append((row, table, entry))
    for reference in sorted(sightings):
        found = _table_versions(sightings[reference])
        for language, ids in sorted(audio[reference].items()):
            ambiguous = len(found) > 1 or len(ids) > 1
            for row, table, entry, versions in found:
                scene = table["description"] or table["table"].lower()
                for asset_id in ids:
                    line = {"table": table["table"], "reference": entry["reference"], "index": entry["index"],
                            "texts": dict(sorted(entry["texts"].items())), "versions": versions}
                    if "start" in entry:
                        line.update(start=entry["start"], end=entry.get("end"))
                    where = {"scene": scene, "source": "string_table"}
                    if ambiguous:
                        line["ambiguous"] = where["ambiguous"] = True
                        line["candidates"] = where["candidates"] = len(found) * len(ids)
                    evidence = {"source": row["id"], "detail": "REFERENCE " + entry["reference"] + " in "
                                + table["table"] + " index " + str(entry["index"])}
                    yield {"asset": asset_id, "kind": "line", "value": line, "evidence": evidence}
                    yield {"asset": asset_id, "kind": "scene", "value": where, "evidence": evidence}


BUILTIN = {
    "branch_subdirectory": {"id": "branch_subdirectory", "title": "Speaker directories inside language-parallel branches",
                            "cost": 1, "needs": ["audio"], "run": branch_subdirectory},
    "text_table_reference": {"id": "text_table_reference", "title": "File names matching string table references",
                             "cost": 1, "needs": ["audio", "text"], "run": text_table_reference},
    "voice_clip_inventory": {"id": "voice_clip_inventory", "title": "Voice clips found by speech markers in the path",
                             "cost": 1, "needs": ["audio"], "run": voice_clip_inventory},
    "parallel_tree_variants": {"id": "parallel_tree_variants", "title": "Language-parallel directory trees",
                               "cost": 1, "needs": ["audio"], "run": parallel_tree_variants},
}


_PLUGINS = {"source": None, "found": None}


def _plugins():
    """Extensions installed next to the SDK. Listing them walks every installed package, so it happens once."""
    if _PLUGINS["source"] is entry_points and _PLUGINS["found"] is not None:
        return dict(_PLUGINS["found"])
    found = _discover()
    _PLUGINS.update(source=entry_points, found=dict(found))
    return found


def _discover():
    found = {}
    try:
        points = list(entry_points(group=PLUGIN_GROUP))
    except Exception as error:  # a broken package index must not stop the built-in readers
        print("said: extension lookup failed: " + type(error).__name__, file=sys.stderr)
        return found
    for point in points:
        try:
            value = point.load()
            row = value() if callable(value) else value
            if not _valid(row) or row["id"] in BUILTIN or row["id"] in found:
                continue
            found[row["id"]] = row
        except Exception as error:  # one broken extension is skipped; the others and the built-in ones still work
            print("said: extension skipped: " + type(error).__name__, file=sys.stderr)
            continue
    return found


def registry():
    return {**_plugins(), **BUILTIN}


def _select(providers):
    known = registry()
    if providers is None:
        return list(known.values())
    chosen = []
    for item in providers:
        if isinstance(item, dict):
            if not _valid(item):
                raise ValueError("Invalid evidence provider descriptor")
            chosen.append(item)
        elif item in known:
            chosen.append(known[item])
        else:
            raise ValueError("Unknown evidence provider: " + str(item) + " (known: " + ", ".join(sorted(known)) + ")")
    return chosen


def _claims(row, context):
    out = []
    for claim in row["run"](context):
        if (not isinstance(claim, dict) or claim.get("asset") not in context.by_id
                or claim.get("kind") not in CLAIM_KINDS or not isinstance(claim.get("value"), dict)
                or not isinstance(claim.get("evidence"), dict)):
            raise ValueError("Invalid claim from provider " + row["id"])
        out.append({"asset": claim["asset"], "kind": claim["kind"], "value": claim["value"],
                    "provider": row["id"], "evidence": claim["evidence"], "status": "candidate"})
    return out


def _summary(audio_ids, claims):
    per = defaultdict(list)
    for claim in claims:
        if claim["asset"] in audio_ids:
            per[claim["asset"]].append(claim)
    with_line = with_scene = ambiguous = 0
    for items in per.values():
        lines = {json.dumps(c["value"], sort_keys=True) for c in items if c["kind"] == "line"}
        unclear = (any(c["value"].get("ambiguous") for c in items if c["kind"] in {"line", "scene"})
                   or len(lines) > 1)
        if unclear:
            ambiguous += 1
        elif lines:
            with_line += 1
        if not unclear and any(c["kind"] == "scene" for c in items):
            with_scene += 1
    return {"audio_assets": len(audio_ids), "audio_with_line": with_line, "audio_with_scene": with_scene,
            "audio_ambiguous": ambiguous, "audio_without_claim": len(audio_ids) - len(per)}


def collect(root, *, providers=None, max_cost=2, max_files=adapters.DEFAULT_MAX_FILES, auto_install=None, _side=None):
    """Counts only, never percentages. Invariant: audio_assets == audio_with_line + audio_ambiguous
    + audio_without_claim + (audio with claims that are neither ambiguous nor carry a line claim)."""
    chosen = sorted(_select(providers), key=lambda row: (row["cost"], row["id"]))
    wanted = sorted({kind for row in chosen if row["cost"] <= max_cost for kind in row["needs"]} | {"audio"})
    options = {"max_files": max_files, "auto_install": auto_install}
    listed = adapters.assets(root, kinds=tuple(wanted), **options)
    assets = listed["assets"]
    cache, ran, skipped, claims, complete = {}, [], [], [], bool(listed["complete"])
    root_name = Path(root).resolve().name
    for row in chosen:
        if row["cost"] > max_cost:
            skipped.append({"id": row["id"], "cost": row["cost"], "reason": "above_max_cost"})
            continue
        context = Context(root, assets, root_name, cache, options)
        try:
            found = _claims(row, context)
        except Exception:
            skipped.append({"id": row["id"], "cost": row["cost"], "reason": "failed"})
            complete = False
            continue
        entry = {"id": row["id"], "cost": row["cost"], "claims": len(found), "text_reads": context.text_reads}
        if context.notes:
            entry["notes"] = dict(sorted(context.notes.items()))
        ran.append(entry)
        claims.extend(found)
    if _side is not None:  # internal hand-over for said.game.lines; never part of the document
        _side.update(assets=assets, tables=cache.get("memo", {}).get("tables", []),
                     unread=listed.get("unread", []), files_seen=listed.get("files_seen", 0),
                     truncated=listed.get("truncated"),
                     missing_readers=[{"id": row["id"], "install": row.get("install"), "containers": row.get("containers")}
                                      for row in listed.get("skipped_adapters", [])])
    claims.sort(key=lambda c: (c["asset"], c["kind"], c["provider"], json.dumps(c["value"], sort_keys=True)))
    audio_ids = {row["id"] for row in assets if row["kind"] == "audio"}
    return {"schema": SCHEMA, "complete": complete, "providers": ran, "skipped_providers": skipped,
            "summary": _summary(audio_ids, claims), "claims": claims}
