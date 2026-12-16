"""Local multi-target speech and effect porting with template-bound reviews."""
import hashlib
import io
import json
import re
import zipfile
from collections import Counter

from . import port_audio
from .mod import STAMP
from .port_afs import inspect_afs, replace_afs
from .zip_assets import _safe

from .port_platforms import PLATFORMS
MAX_BYTES = 64 * 1024**2
MAX_ENTRIES = 2048
MAX_EDITS = 64
PROFILE = "said.port.mapping.v1"
SCHEMA = "said.port.review.v1"


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _json(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()


def _check_name(name):
    if (type(name) is not str or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_. ()-]{0,117}\.[a-zA-Z0-9]{1,6}",name)
            or not _safe(name) or ".." in name
            or re.match(r"(?i)^(?:CON|PRN|AUX|NUL|COM\d|LPT\d) *\.", name)):
        raise ValueError("filename")
    if re.search(r"(?i)(?:^|[_. -])(music|songs?|soundtrack|bgm|ost)(?:[_. -]|$)", name):
        raise ValueError("speech_only")


def _member(raw, row):
    return raw[row["offset"]:row["offset"]+row["size"]]


def observations(raw):
    """Bounded header survey. Never infer archive boundaries from a byte match."""
    hits = []
    for magic,label in ((b"AFS\0","afs"), (b"VAGp","vag"), (b"gcaxDTPK","gcax"),
                        (b"(c)CRI","cri"), (b"OggS","ogg"), (b"AIXF","aix"),
                        (b"RIFF","riff"), (b"CPK ","cpk"), (b"FSB5","fsb5")):
        pos = 0
        for _ in range(8):
            pos = raw.find(magic,pos)
            if pos<0:
                break
            info = {"offset":pos, "signature":label}
            if label == "cri" and pos>=20:
                # A CRI marker on its own does not prove that the preceding data is ADX.
                nearby = raw[max(0,pos-1024):pos]
                for i in range(len(nearby)-20,-1,-1):
                    if (nearby[i:i+2]==b"\x80\x00" and
                            int.from_bytes(nearby[i+2:i+4],"big")==len(nearby)-i+2):
                        variant = nearby[i+4]
                        if variant in (2,3,4,16,17):
                            info.update(signature="ahx" if variant>=16 else "adx",
                                        offset=pos-len(nearby)+i)
                        break
            hits.append(info)
            pos+=len(magic)
    return sorted(hits,key=lambda hit:hit["offset"])[:24]


def scan(name, raw, metadata=None):
    """Expose observations, never use a suggested platform to identify a codec."""
    _check_name(name)
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("size")
    result = {"name": name, "bytes": len(raw), "sha256":_hash(raw)}
    kind = None
    if metadata is not None:
        if not name.lower().endswith(".dat") or type(metadata) is not bytes or not 0 < len(metadata) <= 512*1024:
            raise ValueError("table")
        from .port_dat import inspect_dat
        try:
            rows = inspect_dat(raw, metadata)
        except ValueError as exc:
            raise ValueError("table") from exc
        result["metadata"] = _hash(metadata)
        kind = "dat"
    elif raw.startswith(b"AFS\0"):
        kind = "afs"
        try:
            rows = inspect_afs(raw)
        except ValueError as exc:
            raise ValueError("afs") from exc
    else:
        info = port_audio.describe(raw)
        if info.get("issue"):
            result["markers"] = observations(raw)
        if info["format"] == "gcax":
            from .port_gcax import inspect_gcax
            try:
                sounds = inspect_gcax(raw)
            except ValueError:
                pass
            else:
                result["readonly"] = {"members":len(sounds), "rates":sorted({s["rate"] for s in sounds})}
        if info.get("issue") and name.casefold() == "snd.dat":
            result["hint"] = "table"
        rows = [dict(index=0, offset=0, size=len(raw), name=name)]
    if not 0 < len(rows) <= MAX_ENTRIES:
        raise ValueError("entries")
    for row in rows:
        meta = port_audio.describe(_member(raw, row)) if kind else info
        row.update(meta)
    result.update(format=kind or info["format"], bank=bool(kind), entries=rows)
    return result


def _sources(mod, base):
    if not mod["bank"]:
        if base and base["bank"]:
            raise ValueError("pair")
        return [0]
    if not base:
        raise ValueError("base")
    if (mod["format"] != base["format"] or len(mod["entries"]) != len(base["entries"])
            or any(a["name"] != b["name"] or bool(a["size"]) != bool(b["size"])
                   for a,b in zip(mod["entries"], base["entries"]))):
        raise ValueError("pair")
    # Refuse to treat moves of existing members as new voice takes.
    old = {r["sha256"] for r in base["entries"] if r["size"]}
    changed = [r["index"] for r in mod["entries"]
               if r["sha256"] != base["entries"][r["index"]]["sha256"]]
    if any(mod["entries"][i]["sha256"] in old for i in changed):
        raise ValueError("pair")
    if not changed:
        raise ValueError("unchanged")
    if len(changed) > MAX_EDITS:
        raise ValueError("edits")
    return changed


def _stem(row):
    return (row.get("name") or "").casefold().rsplit(".",1)[0]


def _match(original, entries, single):
    if len(entries) == 1 and single:
        return 0, "direct"
    exact = [r["index"] for r in entries if r["size"] and r["sha256"] == original["sha256"]]
    if len(exact) == 1:
        return exact[0], "exact"
    names = [r["index"] for r in entries if _stem(original) and _stem(r) == _stem(original) and r["size"]]
    if len(names) == 1:
        return names[0], "name"
    return None, "choose"


def _identity(item):
    return {k:item[k] for k in ("sha256","format","metadata") if k in item}


def _mapping(bindings, codes, ids):
    if type(bindings) is not dict or set(bindings)-set(codes):
        raise ValueError("mapping")
    for slots in bindings.values():
        if type(slots) is not dict or set(slots)-{str(i) for i in ids}:
            raise ValueError("mapping")
        if any(type(x) is not int or x < 0 for x in slots.values()):
            raise ValueError("mapping")


def _filename(game, code, target):
    name = target["name"]
    ext = name.rsplit(".",1)[1].lower()
    if target["format"] in ("flac","float32"):
        raise ValueError("input_only")
    if ext not in (target["format"], "bin", "dat"):
        raise ValueError("suffix")
    folder = ""
    if (game == "riders" and code == "pc" and target["format"] == "afs"
            and name.upper() in ("VOICE_E.AFS","VOICE.AFS","V_CHAO_E.AFS","V_CHAO_J.AFS")):
        folder = "Data/Voice/"
    return code.upper()+"/"+folder+name


def _create(raw, target, edits, metadata):
    if target["format"] == "afs":
        return replace_afs(raw, edits)
    if target["format"] == "dat":
        from .port_dat import replace_dat
        return replace_dat(raw, metadata, edits)
    return edits[0]


def _verify(raw, output, target, edits):
    if len(raw) != len(output):
        raise ValueError("verify")
    view, before, cursor = memoryview(output), memoryview(raw), 0
    for i in sorted(edits,key=lambda j:target["entries"][j]["offset"]):
        slot = target["entries"][i]
        a, b = slot["offset"], slot["offset"] + slot["size"]
        if a < cursor or view[cursor:a] != before[cursor:a] or view[a:b] != edits[i]:
            raise ValueError("verify")
        cursor = b
    if view[cursor:] != before[cursor:]:
        raise ValueError("verify")


def _summary(item):
    fields = {k:v for k,v in item.items() if k != "entries"}
    fields["counts"] = dict(Counter(r["format"] for r in item["entries"]))
    return fields


def _error(exc):
    code = str(exc)
    if code in {"input_only","decoder","length","size","speech_only","filename","stereo","phase","peak","rates","silent",
                "duration","encode","converter","unsupported","verify","unchanged","choose","duplicate",
                "suffix","table","afs","entries","mapping","budget","count","profile","base","pair","edits"}:
        return code
    return "unsupported"


def prepare(files, *, game="general", source="take", mapping=None, profile=None, fold=False, tables=None):
    """Files are explicitly supplied (basename, bytes) tuples keyed by mod/base or catalogue ID."""
    if (game not in ("general","riders") or source not in (*PLATFORMS,"take") or type(fold) is not bool
            or type(files) is not dict or "mod" not in files or set(files)-{"mod","base",*PLATFORMS}):
        raise ValueError("files")
    codes = [k for k in PLATFORMS if k in files]
    if not codes or source in codes:
        raise ValueError("targets")
    if tables is None:
        tables = {}
    if (type(tables) is not dict or set(tables)-set(files) or any(type(v) is not bytes for v in tables.values())
            or sum(len(raw) for _,raw in files.values()) + sum(map(len,tables.values())) > MAX_BYTES):
        raise ValueError("size")
    scans = {k:scan(*files[k], tables.get(k)) for k in ("mod","base") if k in files}
    mod, base = scans["mod"], scans.get("base")
    changes = _sources(mod, base)
    originals = base or mod
    if any(mod["entries"][i].get("issue") for i in changes):
        raise ValueError("source_format")
    if sum(mod["entries"][i]["frames"] * mod["entries"][i]["channels"] for i in changes) > 5_000_000:
        raise ValueError("budget")
    if mapping is None:
        mapping = {}
    _mapping(mapping, codes, changes)
    bind = {"schema":PROFILE, "game":game, "source":source,
            "original":_identity(originals), "targets":{}, "changes":changes}
    report = {"schema":SCHEMA, "game":game, "source":source, "fold":fold,
              "mod":_summary(mod), "base":_summary(base) if base else None,
              "edits":[mod["entries"][i] for i in changes], "outputs":{}}
    for code in codes:
        try:
            scans[code] = scan(*files[code], tables.get(code))
            bind["targets"][code] = _identity(scans[code])
        except ValueError as exc:
            report["outputs"][code] = {"issue":_error(exc)}
    if profile is not None:
        if (type(profile) is not dict or "mapping" not in profile or
                _json({k:v for k,v in profile.items() if k != "mapping"}) != _json(bind)):
            raise ValueError("profile")
        _mapping(profile["mapping"],codes,changes)
    outputs, choices, budget = {}, {}, 0
    comparison_budget = [1_000_000]
    for code in codes:
        if code not in scans:
            continue
        target = scans[code]
        entries = target["entries"]
        raw = files[code][1]
        choices[code] = {}
        row = report["outputs"][code] = {**_summary(target), "slots":entries, "steps":[]}
        try:
            if len(changes)>1 and not target["bank"]:
                raise ValueError("count")
            path = _filename(game,code,target)
            edits = {}
            for i in changes:
                key = str(i)
                src, orig = mod["entries"][i], originals["entries"][i]
                idx, why = _match(orig,entries,len(changes)==1)
                if profile is not None and key in profile["mapping"].get(code,{}):
                    idx, why = profile["mapping"][code][key], "profile"
                if key in mapping.get(code,{}):
                    idx, why = mapping[code][key], "manual"
                match = None
                if base and why in ("choose","name"):
                    match = port_audio.correlate(_member(files["base"][1],orig),orig,
                                                 raw,entries,comparison_budget)
                    if match is not None:
                        if idx is not None and idx != match[0]:
                            idx, why = None, "conflict"
                        else:
                            idx, why = match[0], "sound"
                step = {"from":i, "to":idx, "method":why}
                if match is not None:
                    step["waveform"] = {"index":match[0],"similarity":match[1]}
                row["steps"].append(step)
                try:
                    if idx is None:
                        raise ValueError("choose")
                    if idx >= len(entries):
                        raise ValueError("mapping")
                    if idx in edits:
                        raise ValueError("duplicate")
                    dest = entries[idx]
                    port_audio.compatible(src,dest,fold)
                    budget += dest["channels"]*dest["frames"]
                    if budget > 8_000_000:
                        raise ValueError("budget")
                    output, proof = port_audio.convert(_member(files["mod"][1],src), src,
                                                        _member(raw,dest), dest, fold)
                    edits[idx] = output
                    choices[code][key] = idx
                    step.update(proof)
                except ValueError as exc:
                    step["issue"] = _error(exc)
            if len(edits) != len(changes):
                row["issue"] = "steps"
                continue
            blob = _create(raw,target,edits,tables.get(code))
            _verify(raw,blob,target,edits)
            outputs[path] = blob
            row.update(path=path,result=_hash(blob))
        except ValueError as exc:
            row["issue"] = _error(exc)
    report["ready"] = len(outputs) == len(codes)
    if report["ready"]:
        report["profile"] = dict(bind,mapping=choices)
        report["review"] = _hash(_json(report))
    return report, outputs if report["ready"] else {}


def _take_record(raw):
    """Project only technical fields. A checksum does not make arbitrary metadata safe."""
    from said.core.wav_mark import read_wav

    doc = read_wav(raw)
    settings = doc["settings"]
    evidence = {"marked_sha256": _hash(raw), "original_sha256": doc["content_sha256"]}
    if re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}(?:(?:a|b|rc)\d{1,5})?", doc["said_version"]):
        evidence["said_version"] = doc["said_version"]
    if settings["workflow"] not in ("take", "episode-dialogue"):
        return evidence
    evidence.update(workflow=settings["workflow"], workflow_version=settings["workflow_version"])
    def numeric(row, fields):
        return {key:row[key] for key in fields if type(row.get(key)) in (bool,int,float)}
    evidence.update(numeric(settings, ("sample_rate","channels","start_frame","stop_frame","gain","dry",
                                       "placements","frames","studio","align_activity")))
    for key, fields, limit in (("edits", ("start","end","pitch","infill"), 24),
                               ("effects", ("frame","trim","level","frames"), 16)):
        rows = settings.get(key)
        if isinstance(rows, list) and len(rows) <= limit and all(isinstance(r, dict) for r in rows):
            evidence[key] = [numeric(row, fields) for row in rows]
    from said.core.render_mark import engine_ids, engine_revisions
    evidence["models"] = engine_ids(settings["models"])
    versions = engine_revisions(settings.get("model_revisions", []))
    evidence["model_revisions"] = [row for row in versions["model_revisions"]
                                   if row["engine"] in evidence["models"]]
    return evidence


def export(files, *, review, confirmed, **options):
    report, outputs = prepare(files, **options)
    if confirmed is not True or not report["ready"] or review != report["review"]:
        raise ValueError("review")
    from said.core.render_mark import archive_comment, read_archive

    buf = io.BytesIO()
    extra = {}
    if len(report["edits"]) == 1:
        extra["slots"] = []
        for code, output in report["outputs"].items():
            step = output["steps"][0]
            slot = output["slots"][step["to"]]
            extra["slots"].append({"platform": code, "format": slot["format"],
                                   "file_sha256": output["result"], "slot_sha256": step["sha256"],
                                   "offset": slot["offset"], "size": slot["size"]})
    if len(report["edits"]) == 1 and report["edits"][0].get("marked"):
        extra["source_take"] = _take_record(_member(files["mod"][1],report["edits"][0]))
    members = {**outputs, "port-profile.json": _json(report["profile"]), "report.json": _json(report)}
    with zipfile.ZipFile(buf,"w") as archive:
        for path, data in sorted(members.items()):
            archive.writestr(zipfile.ZipInfo(path,STAMP),data)
        archive.comment = archive_comment(
            {"workflow": "mod-port", "source": report["source"], "targets": sorted(report["outputs"]),
             "game": report["game"], "fold": report["fold"], "review_sha256": review,
             "changes": len(report["edits"]), **extra}, {key: _hash(value) for key, value in members.items()})
    buf.seek(0)
    with zipfile.ZipFile(buf) as archive:
        if read_archive(archive)["settings"]["review_sha256"] != review:
            raise ValueError("verify")
    return buf.getvalue()
