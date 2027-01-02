"""Local, restartable voice clip projects. The client never supplies a filesystem root."""
import base64
import csv
from difflib import SequenceMatcher
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import shutil
import tempfile
import threading
import time
import unicodedata
import uuid
import wave

from ..core.jobs import now, project_lock, read_json, rename_exclusive, write_receipt, JobLockedError
from ..review.files import read_stable_bytes
from ..text.print_translation import SOURCES, source_key
from ..dialogue.cascade import recognize_recording, recording_batch, recording_word_times
from .dialogue_batch import guided_reference, reference
from .text_editor import render_preview, render_with_device, speech_backend
from .workspaces import local_path, plain


MAX_CLIPS = 2000
# Multilingual text, recognition results and take metadata can exceed 4 MiB.
MAX_LIST_RECEIPT_BYTES = 16 * 1024**2
RESERVED = {"CON","NUL","PRN","AUX","CONIN$","CONOUT$"} | {
    family+n for family in ("COM","LPT") for n in "0123456789¹²³"
}


def clip_path(value):
    if (not isinstance(value, str) or len(value) > 512 or
            any(not part or part.endswith((" ", ".")) or part.split(".")[0].rstrip().upper() in RESERVED
                or re.search(r'[\\:<>"|?*\x00-\x1f]', part) for part in value.split("/"))
            or Path(value).suffix.lower() not in (".wav",".flac",".mp3",".ogg",".m4a",".opus")):
        raise ValueError("invalid_path")
    return value


def selection_counts(excluded, count):
    # The browser reports counts only. Never persist rejected paths or contents.
    if (not isinstance(excluded,dict) or set(excluded)-{"unreadable","invalid_path"}!={"duplicate","empty","oversized","unsupported"}
            or any(type(n) is not int or n<0 for n in excluded.values())
            or sum(excluded.values())+count > 2**53-1):
        raise ValueError("invalid_selection")
    return dict(presented=count+sum(excluded.values()),selected=count,excluded=excluded)


class SelectionConflict(ValueError):
    def __init__(self, invalid, duplicates):
        super().__init__("invalid_path" if invalid else "duplicate")
        self.invalid = invalid
        self.duplicates = sorted(duplicates)


def selection_plan(entries, count):
    if not isinstance(entries,list) or len(entries)!=count:
        raise ValueError("invalid_selection")
    seen, invalid, duplicates = {}, [], set()
    for index,entry in enumerate(entries):
        if not isinstance(entry,dict) or set(entry)!={"path","source_hash"}:
            raise ValueError("invalid_selection")
        digest=entry["source_hash"]
        if not isinstance(digest,str) or not re.fullmatch("[0-9a-f]{64}",digest):
            raise ValueError("invalid_selection")
        try:
            name=clip_path(entry["path"]).casefold()
        except ValueError:
            invalid.append(index)
            continue
        if name in seen:
            duplicates.update((seen[name],index))
        else:
            seen[name]=index
    if invalid or duplicates:
        raise SelectionConflict(invalid,duplicates)
    return entries


def decode(raw):
    if not 0 < len(raw) <= 5*1024**2:
        raise ValueError("voice_length")
    if raw.startswith(b"RIFF") and raw[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(raw)) as source:
                if source.getparams()[:3] == (1,2,16000):
                    frames = source.getnframes()
                    if not 16000 <= frames <= 240000 or len(source.readframes(frames)) != 2*frames:
                        raise ValueError("voice_length")
                    if len(raw) == 44+frames*2 and raw[36:40] == b"data":
                        return raw
        except (wave.Error,EOFError):
            pass
    pcm = subprocess.run(["ffmpeg","-nostdin","-v","error","-protocol_whitelist","pipe",
                          "-format_whitelist","wav,flac,mp3,ogg,mov","-i","pipe:0","-t","16",
                          "-vn","-ac","1","-ar","16000","-f","s16le","pipe:1"],
                         input=raw,capture_output=True,check=True,timeout=30).stdout
    if not 32000 <= len(pcm) <= 480000:
        raise ValueError("voice_length")
    output = io.BytesIO()
    with wave.open(output,"wb") as stream:
        stream.setparams((1,2,16000,0,"NONE","NONE"))
        stream.writeframes(pcm)
    return output.getvalue()



def decode_source(raw):
    audio = decode(raw)
    # Inspect the decoded mono signal only. Never threshold quiet dialogue.
    with wave.open(io.BytesIO(audio)) as stream:
        samples = stream.readframes(stream.getnframes())
    if samples and not samples.strip(b"\0"):
        raise ValueError("digital_silence")
    return audio


EFFECTS = {
    "phone": "highpass=f=300:p=2,lowpass=f=3400:p=2",
    "radio": "highpass=f=450:p=2,lowpass=f=2600:p=2,acompressor=threshold=0.1:ratio=4:attack=5:release=60:makeup=2",
}


def channel_hint(audio, path, *, balance=None):
    """Suggest listening only. A narrow spectrum cannot identify a device."""
    try:
        import numpy as np
    except ImportError:
        return None
    # decode_source supplies canonical 16 kHz mono PCM. Sample at most 64
    # windows across the whole clip. Ignore pauses, clicks and isolated tones.
    size = 1024
    x = np.frombuffer(audio, dtype="<i2", offset=44)
    n = len(x)//size
    if n<6:
        return None
    frames = x[:n*size].reshape(n,size)[np.linspace(0,n-1,min(n,64),dtype=int)]/32768.
    energy = np.mean(frames**2,axis=1)
    frames = frames[energy>max(1e-8,energy.max()*.01)]
    if len(frames)<6:
        return None
    power = np.abs(np.fft.rfft(frames*np.hanning(size)))**2
    hz = np.fft.rfftfreq(size,1/16000)
    def level(lo,hi):
        return 10*np.log10(power[:,(hz>=lo)&(hz<hi)].mean(axis=1)+1e-12)
    mid = level(450,1250)
    upper = level(1600,2400)
    present = (upper>mid-30)&(upper<mid+20)&(mid>-50)
    if present.sum()<max(6,len(frames)//2):
        return None
    if balance is not None:
        # Coarse relative energy for choosing contrasting listening examples.
        # No pitch or waveform, and no speaker identity inference.
        for lo,hi in ((80,250),(250,450),(450,800),(800,1250),(1250,2000),(2000,3200),(3200,5200)):
            db = np.median((level(lo,hi)-mid)[present])
            balance.append(round(float(np.clip(db,-45,30))))
    bass = (level(60,225)-mid)[present]
    treble = (level(5400,6950)-upper)[present]
    if np.mean((bass < -10)&(treble < -35))>=.75:
        return "band"
    # Softer roll-off needs independent evidence. Avoid substrings like radiator.
    if (re.search(r"(?:^|[\W_])(?:radio|funk|intercom|walkie|phone|telefon|telephone|comms)(?=$|[\W_]|[0-9])",
                  path.casefold()) and bass.mean()<7 and treble.mean() < -21
            and (level(35,105)-mid)[present].mean() < -8):
        return "band_path"
    return None


def filter_take(raw, effect):
    """Filter only a rendered mono take, before the existing provenance mark."""
    if effect not in EFFECTS:
        raise ValueError("invalid_selection")
    with wave.open(io.BytesIO(raw)) as stream:
        if stream.getparams()[:3] != (1,2,44100):
            raise ValueError("invalid_pcm")
        frames = stream.getnframes()
        data = stream.readframes(frames)
    if not frames or len(data)!=frames*2:
        raise ValueError("invalid_pcm")
    pcm = subprocess.run(["ffmpeg","-nostdin","-v","error","-protocol_whitelist","pipe",
                          "-f","s16le","-ar","44100","-ac","1","-i","pipe:0","-af",EFFECTS[effect],
                          "-f","s16le","pipe:1"],input=data,capture_output=True,check=True,timeout=30).stdout
    if len(pcm)!=len(data) or not any(pcm):
        raise ValueError("invalid_pcm")
    output = io.BytesIO()
    with wave.open(output,"wb") as stream:
        stream.setparams((1,2,44100,0,"NONE","NONE"))
        stream.writeframes(pcm)
    return output.getvalue()


def effect_take(clean, effect):
    from ..core.wav_mark import mark_wav,read_wav,restore_wav
    settings = read_wav(clean)["settings"]
    if settings.get("workflow")!="take" or "channel_effect" in settings:
        raise ValueError("stale")
    if effect=="none":
        return clean
    filtered = filter_take(restore_wav(clean),effect)
    return mark_wav(filtered,dict(settings,channel_effect=effect))


def store(path, raw):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("xb") as stream:
        stream.write(raw)


def read(root, row, kind):
    relative = row[kind+"_file"]
    path = local_path(root,relative)
    if path.stat().st_size > 16*1024**2:
        raise ValueError("stale")
    raw = read_stable_bytes(path,limit=16*1024**2)
    if hashlib.sha256(raw).hexdigest() != row[kind+"_hash"]:
        raise ValueError("stale")
    return raw


def wav_path(name):
    name = clip_path(name)
    return name if name.lower().endswith(".wav") else name+".wav"


def export_batch(folder, doc, *, partial_count=None, verify_only=False, allow_missing=False):
    rows, revision = doc["rows"], doc["revision"]
    if (type(revision) is not int or revision < 0 or len(rows) != doc["count"]
            or not 1 <= len(rows) <= MAX_CLIPS):
        raise ValueError("incomplete")
    if partial_count is not None:
        if type(partial_count) is not int or not 0 < partial_count < len(rows):
            raise ValueError("incomplete")
        rows = [row for row in rows if row.get("take")]
        if len(rows) != partial_count:
            raise ValueError("stale")
    elif not all(row.get("take") for row in rows):
        raise ValueError("incomplete")
    paths = [wav_path(row["path"]) for row in rows]
    folded = {name.casefold() for name in paths}
    if len(folded)!=len(rows) or any(parent.as_posix().casefold() in folded
                                    for name in paths for parent in Path(name).parents):
        raise ValueError("export_collision")
    for row,name in zip(rows,paths):
        parts = row["take_file"].split("/",2)
        if (len(parts)!=3 or parts[0]!="Output" or parts[2]!=name
                or not re.fullmatch(r"[0-9]{1,18}",parts[1]) or int(parts[1])>=revision):
            raise ValueError("stale")
    parent = local_path(folder,"Exports")
    if not verify_only:
        parent.mkdir(exist_ok=True)
    prefix = "DE-partial" if partial_count is not None else "DE"
    target = local_path(parent,f"{prefix}-{revision}")
    def verify(directory):
        names = set()
        def fail(error):
            raise error
        for current,dirs,entries in directory.walk(on_error=fail):
            for name in dirs:
                plain(current/name)
            for name in entries:
                names.add(plain(current/name).relative_to(directory).as_posix())
        if names != set(paths):
            raise ValueError("export_changed")
        for row,name in zip(rows,paths):
            data = read_stable_bytes(local_path(directory,name),limit=16*1024**2)
            if hashlib.sha256(data).hexdigest()!=row["take_hash"]:
                raise ValueError("export_changed")
    if verify_only and allow_missing and not target.exists():
        return {"revision":revision,"missing":True}
    if verify_only and not target.is_dir():
        raise ValueError("export_changed")
    if verify_only or target.exists():
        verify(target)
    else:
        size = sum(local_path(folder,row["take_file"]).stat().st_size for row in rows)
        if shutil.disk_usage(parent).free < size:
            raise ValueError("export_space")
        with tempfile.TemporaryDirectory(prefix=".pending-",dir=parent) as tmp:
            stage = Path(tmp)
            for row,name in zip(rows,paths):
                store(local_path(stage,name),read(folder,row,"take"))
            verify(stage)
            rename_exclusive(stage,target)
    result = {"folder":str(target),"count":len(rows),"revision":revision,"paths":paths}
    if partial_count is not None:
        result.update(partial=True,total=doc["count"])
    return result


def adjacent_index(rows, index, step=-1):
    folder = Path(rows[index]["path"]).parent
    for pos in range(index+step,len(rows) if step>0 else -1,step):
        before = rows[pos]
        if Path(before["path"]).parent != folder:
            break
        if before.get("held"):
            continue
        return pos
    return None


def adjacent_cue(rows, index, language, step=-1):
    pos = adjacent_index(rows,index,step)
    if pos is not None:
        before = rows[pos]
        if (before.get("source") and before.get("target") and not before.get("source_error")
                and before.get("language") == language):
            return before["source"], before["target"]
    return None


def translated_line(disc, rows, index, audio, source, locale, data, *, context=True, comparison=None):
    if locale == "auto":
        raise ValueError("voice_language")
    if locale != "de" and not source_key(locale):
        raise ValueError("unsupported_source")
    if locale != "de" and data.get("noncommercial") is not True:
        raise ValueError("translation_consent")
    previous = adjacent_cue(rows,index,locale) if context and locale != "de" else None
    options = {}
    if comparison is not None:
        if data.get("following") is True:
            following = adjacent_cue(rows,index,locale,1)
            if not following or locale=="de":
                raise ValueError("invalid_selection")
            options["following"] = comparison["following"] = following
        if previous or options:
            options["comparison"] = comparison
    _,target = disc._prepare_line(audio,source,"",locale,previous,**options)
    if not target or not target.strip():
        raise ValueError("translation")
    if len(target)>400:
        raise ValueError("translation_length")
    return target,previous


# Keep the existing zh project code for simplified Chinese. Whisper hears
# both script choices as zh, while translation needs the explicit script.
SOURCE_LANGUAGES = ("de", *("zh" if key=="zh-Hans" else key for key in SOURCES))


def recording_locale(locale):
    # Keep recognizer, saved project and language selector on the same codes.
    if isinstance(locale,str) and re.fullmatch(
            r"(?:zh(?:[-_](?:cmn|yue))?|cmn|yue)(?:[-_]Han[st])?(?:[-_][a-z]{2})?",
            locale,re.IGNORECASE | re.ASCII):
        key = source_key(locale)
        return "zh" if key=="zh-Hans" else key
    return locale


def batch_options(data):
    locale = recording_locale(data.get("locale","auto"))
    backend = data.get("backend","cpu")
    if (backend not in ("auto","cpu","vulkan")
            or locale not in ("auto",*SOURCE_LANGUAGES)):
        raise ValueError("invalid_selection")
    return locale, backend


def batch_preferences(data):
    # This allowlist must never include consent, credentials or paths.
    prefs = {name:True for name in ("reuse_exact","retry_pronunciation","fullscreen_pause")
             if data.get(name) is True}
    limit = data.get("retry_limit") if prefs.get("retry_pronunciation") else None
    if limit is not None:
        if type(limit) is not int or not 1 <= limit <= MAX_CLIPS:
            raise ValueError("invalid_selection")
        prefs["retry_limit"] = limit
    return prefs


def remember_batch(server, key, revision, prefs):
    # Settings alone do not invalidate existing audio, exports or edit revisions.
    root = plain(Path(server.disc.output)/"QuickAudio")
    folder = local_path(root,key)
    path = local_path(folder,"project.json")
    with project_lock(folder,"quick-audio",write_status=False):
        current = json.loads(path.read_bytes())
        if current["id"] != key or current["revision"] != revision:
            raise ValueError("stale")
        if current.get("batch_preferences",{}) == prefs:
            return
        if prefs:
            current["batch_preferences"] = prefs
        else:
            current.pop("batch_preferences",None)
        write_receipt(path,current,full_snapshot=True,replace_wait=0.25)


def reviewable(row):
    return (row.get("take") and not row.get("held") and not row.get("check_pending")
            and row.get("issue") in (None,"","timing","pronunciation_review","ending")
            and (row.get("issue") or row.get("timing_review") or row.get("contour")=="unavailable"))


TAKE_FIELDS = ("take_file","take_hash","clean_file","clean_hash","reused_from","heard","pronunciation_ranges","mismatch_jumps","check_pending","window_ms","duration_ms",
               "slot_ms","tempo","attempts","timing_review","pause_shift_ms","contour","reviewed_hash","take_variant","cpu_fallback")


def take_state(row):
    return {k:row[k] for k in (*TAKE_FIELDS,"delivery","issue","backend","effect") if k in row}


def retire_take(row):
    if row.get("take"):
        row.update(previous_file=row["take_file"],previous_hash=row["take_hash"])
    for old in (*TAKE_FIELDS,"previous_take","retry_outcome"):
        row.pop(old,None)
    row.update(take=False,delivery="")


def queue_voice(row, index):
    retire_take(row)
    row.update(voice=index,issue="voice_pending")


def set_language_holds(rows, language, count, *, keep_unknown=False, selection=None):
    """Change one group atomically, retaining individual holds and all renders."""
    if type(count) is not int or count<1 or not isinstance(language,str) or type(keep_unknown) is not bool:
        raise ValueError("invalid_selection")
    marked = [row for row in rows if row.get("held_for_language")]
    if language:
        pending = [i for i,row in enumerate(rows) if not row.get("take") and not row.get("held")]
        effective = {}
        for i in pending:
            override = rows[i].get("source_locale")
            effective[i] = (override if override and override not in ("auto","batch")
                            else rows[i].get("detected_language"))
        excluded = {i for i,code in effective.items() if code != language and (code or not keep_unknown)}
        corrected = any(code != rows[i].get("detected_language") for i,code in effective.items())
        if corrected or selection is not None:
            if (not isinstance(selection,list) or any(type(i) is not int for i in selection)
                    or selection != sorted(excluded)):
                raise ValueError("invalid_selection")
        if marked or language not in effective.values() or len(excluded)!=count:
            raise ValueError("invalid_selection")
        if any(row.get("voice",i)!=i and row["voice"] in excluded for i,row in enumerate(rows)):
            raise ValueError("voice_in_use")
        for i in excluded:
            rows[i].update(held=True,held_for_language=language)
    else:
        if keep_unknown or len(marked)!=count or any(not row.get("held") or row.get("take") for row in marked):
            raise ValueError("invalid_selection")
        for row in marked:
            row.pop("held")
            row.pop("held_for_language")


SHEET_HEADER = ["Datei","Original","Ziel","Stand"]


def sheet_stamp(doc, row):
    state = [doc["id"],row["path"],row["source_hash"],row.get("source",""),row.get("target","")]
    return "v1-"+hashlib.sha256(json.dumps(state,ensure_ascii=False).encode()).hexdigest()


def script_sheet(doc):
    from ..text.format_export import _FORMULA
    def cell(text):
        return "'"+text if text.startswith("'") or _FORMULA.match(text) else text
    stream = io.StringIO(newline="")
    writer = csv.writer(stream,delimiter="\t")
    writer.writerow(SHEET_HEADER)
    for row in doc["rows"]:
        writer.writerow([cell(row.get(k,"")) for k in ("path","source","target")]+[sheet_stamp(doc,row)])
    sheet = stream.getvalue()
    if len(json.dumps(sheet,ensure_ascii=False).encode())>7*1024**2:
        raise ValueError("invalid_sheet")
    return sheet


class SheetError(ValueError):
    def __init__(self,line,code="invalid_sheet"):
        super().__init__(code)
        self.line = line


def import_script(doc, sheet):
    from ..native.runtime import compile_line
    from ..text.format_export import _FORMULA
    if not isinstance(sheet,str) or len(sheet.encode())>7*1024**2:
        raise ValueError("invalid_sheet")
    table = csv.reader(io.StringIO(sheet.removeprefix("\ufeff"),newline=""),delimiter="\t",strict=True)
    header = next(table,None)
    if header not in (SHEET_HEADER,SHEET_HEADER[:3]):
        raise SheetError(table.line_num)
    rows = doc["rows"]
    positions = {row["path"]:i for i,row in enumerate(rows)}
    seen, changes, prompts = set(), {}, set()
    for fields in table:
        if not fields:
            continue
        if len(fields)!=len(header):
            raise SheetError(table.line_num)
        if header==SHEET_HEADER:
            fields = [v[1:] if v.startswith("'") and (v.startswith("''") or _FORMULA.match(v[1:]))
                      else v for v in fields]
        path,source,target = fields[:3]
        if path not in positions or path in seen:
            raise SheetError(table.line_num)
        seen.add(path)
        i = positions[path]
        row = rows[i]
        old = row.get("source",""),row.get("target","")
        if header==SHEET_HEADER and fields[3]!=sheet_stamp(doc,row):
            raise SheetError(table.line_num,"stale")
        if (source,target)==old:
            continue
        source,target = source.strip(),target.strip()
        if (source,target)==old:
            continue
        if header!=SHEET_HEADER and ((old[0] and source!=old[0]) or old[1]):
            raise SheetError(table.line_num,"stale")
        if row.get("held") or row.get("source_error") or not source or not target:
            raise SheetError(table.line_num)
        if any(len(v)>400 or re.search(r"[\x00-\x1f<>\[\]]",v) for v in (source,target)):
            raise SheetError(table.line_num)
        try:
            compile_line(target,8)
        except ValueError:
            raise SheetError(table.line_num) from None
        changes[i] = source,target
        if source!=old[0]:
            prompts.add(i)
    linked = {i for i,row in enumerate(rows) if row.get("take") and row.get("voice") in prompts and i not in changes}
    affected = sorted(changes.keys()|linked)
    token = hashlib.sha256(json.dumps([doc["id"],doc["revision"],sheet],ensure_ascii=False).encode()).hexdigest()
    preview = dict(token=token,edited=len(changes),renders=sum(bool(rows[i].get("take")) for i in affected),
                   paths=[rows[i]["path"] for i in affected])
    for i,(source,target) in changes.items():
        row = rows[i]
        retire_take(row)
        row.update(source=source,target=target,issue="")
    queue_prompt_changes(rows,prompts)
    return preview


class VoiceSampleError(ValueError):
    def __init__(self,index,*,missing_text=False):
        super().__init__("voice_review")
        self.index = index
        self.missing_text = missing_text


def voice_row(doc, index):
    # Imported prompts are appended after the fixed input range, never exported as clips.
    if type(index) is not int or index<0:
        raise ValueError("invalid_selection")
    if index<len(doc["rows"]):
        return doc["rows"][index]
    offset = index-doc["count"]
    if len(doc["rows"])!=doc["count"] or not 0<=offset<len(doc.get("samples",())):
        raise ValueError("invalid_selection")
    return doc["samples"][offset]


def voice_sample(folder, doc, index):
    speaker = voice_row(doc,index)
    if speaker.get("source_error"):
        raise VoiceSampleError(index)
    if not speaker.get("source"):
        raise VoiceSampleError(index,missing_text=True)
    try:
        return decode_source(read(folder,speaker,"source"))
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        raise VoiceSampleError(index) from exc


def assign_role_voice(folder, doc, index, role):
    rows = doc["rows"]
    speaker = rows[index]
    if (not isinstance(role,str) or not role.strip() or role != speaker.get("role")
            or not speaker.get("source")):
        raise ValueError("invalid_selection")
    voice_sample(folder,doc,index)
    for pos, row in enumerate(rows):
        if not row.get("held") and row.get("role") == role and row.get("voice",pos) != index:
            queue_voice(row,index)


def pronunciation_tokens(text):
    """Keep word boundaries, sharp s and meaningful numeric punctuation."""
    for match in re.finditer(r"\w[\w\u0300-\u036f]*|(?<=\d)[.,:/](?=\d)|[+−\-](?=\s*\d)|[%‰€$£°]", text):
        value = unicodedata.normalize("NFC", match.group()).lower().replace("−", "-")
        yield value, match.span()


def pronunciation_ranges(target, heard, anchors=None):
    """Code point offsets into both original strings, including missing words."""
    left, right = list(pronunciation_tokens(target)), list(pronunciation_tokens(heard))
    a, b = [v for v,_ in left], [v for v,_ in right]
    if a == b:
        return None
    if len(heard) > 1600:
        return []  # Still flag the take, without aligning an oversized transcript.
    ranges = [[], []]
    for tag,i,j,k,l in SequenceMatcher(None,a,b,autojunk=False).get_opcodes():
        if tag != "equal":
            if anchors is not None and right:
                # Missing speech has no timestamp. Use the adjacent spoken word.
                anchors.append(min(k,len(right)-1))
            if i < j:
                ranges[0].append([left[i][1][0],left[j-1][1][1]])
            if k < l:
                span = [right[k][1][0],right[l-1][1][1]]
                if tag == "insert":
                    # Anchor extra recognized speech before the next word or final punctuation.
                    span.append(left[i][1][0] if i < len(left) else left[-1][1][1] if left else 0)
                ranges[1].append(span)
    # Bound receipt growth for two takes per clip in a full 2,000-line project.
    # Group nearby differences without dropping any changed words.
    for spans in ranges:
        while len(spans) > 12:
            i = min(range(1,len(spans)), key=lambda n: spans[n][0]-spans[n-1][1])
            spans[i-1:i+1] = [[spans[i-1][0],spans[i][1]]]
    return ranges


def mismatch_starts(heard, anchors, starts, duration):
    """Only jump when the recognized words account for the entire transcript."""
    if not anchors or not starts:
        return []
    words = [(token,ms) for word,ms in starts for token,_ in pronunciation_tokens(word)]
    transcript = list(pronunciation_tokens(heard))
    if [v for v,_ in words] != [v for v,_ in transcript]:
        return []
    jumps = {}
    for index in anchors:
        ms = words[index][1]
        if 0 <= ms < duration and ms not in jumps:
            jumps[ms] = [ms,*transcript[index][1]]
            if len(jumps) == 12:
                break
    return list(jumps.values())


def check_pronunciation(disc, row, raw):
    row.pop("reviewed_hash",None)
    row["check_pending"] = True
    row.pop("heard",None)
    row.pop("pronunciation_ranges",None)
    row.pop("mismatch_jumps",None)
    try:
        with recording_word_times() as starts:
            heard = recognize_recording(disc,decode(raw),"de")
    except (ValueError,RuntimeError,ImportError,OSError,subprocess.SubprocessError) as error:
        row["issue"] = "speech_setup" if str(error)=="speech_setup" else "check_failed"
        return
    row.pop("check_pending")
    row["heard"] = heard
    row["issue"] = "timing" if row.get("timing_review") else ""
    anchors = []
    ranges = pronunciation_ranges(row["target"],heard,anchors)
    if ranges is not None:
        if ranges:
            row["pronunciation_ranges"] = ranges
            jumps = mismatch_starts(heard,anchors,starts,row.get("duration_ms",0))
            if jumps:
                row["mismatch_jumps"] = jumps
        row["issue"] = "pronunciation_review"


def folder_key(row):
    parent = Path(row["path"]).parent
    if row.get("role") and parent != Path("."):
        return parent,row["role"]


def folder_samples(rows):
    for pos,candidate in enumerate(rows):
        if candidate.get("take") and candidate.get("source") and candidate.get("voice")==pos:
            key = folder_key(candidate)
            if key:
                yield key,pos


def folder_reference(doc, index):
    if doc.get("folder_voice") and (key := folder_key(doc["rows"][index])):
        return next((pos for group,pos in folder_samples(doc["rows"]) if group==key),index)
    return index


def folder_defaults(doc):
    # Resolve the current defaults for the editor without saving voice overrides.
    samples = {}
    for key,pos in folder_samples(doc["rows"]):
        samples.setdefault(key,pos)
    return {str(i):samples[key] for i,row in enumerate(doc["rows"])
            if "voice" not in row and (key := folder_key(row)) in samples}


def role_name(role):
    if not isinstance(role,str) or len(role)>80 or not role.isprintable():
        raise ValueError("invalid_selection")
    return role.strip()


def edit_fields(doc, i, data):
    row = doc["rows"][i]
    from ..native.runtime import DIRECTIONS
    voice = data.get("voice",row.get("voice",i))
    if "voice" not in data and "voice" not in row and data.get("role",row.get("role"))==row.get("role"):
        voice = folder_reference(doc,i)
    effect = data.get("effect",row.get("effect","none"))
    if effect not in ("none",*EFFECTS):
        raise ValueError("invalid_selection")
    direction = data.get("direction",row.get("direction","auto"))
    batch_locale, selected = batch_options(dict(locale=data["locale"],backend=data["backend"]))
    override = data.get("source_locale",row.get("source_locale","batch"))
    locale = batch_locale if override=="batch" else batch_options({"locale":override})[0]
    if voice_row(doc,voice).get("held") or direction not in DIRECTIONS:
        raise ValueError("invalid_selection")
    row["role"] = role_name(data.get("role",row.get("role","")))
    for key in ("source","target"):
        text = data.get(key,row.get(key,""))
        if not isinstance(text,str) or len(text)>400:
            raise ValueError("invalid_spoken_text")
        row[key] = text.strip()
    if batch_locale == "auto" and doc["locale"] != "auto":
        # The first processed line persists the new batch setting, even on a setup pause.
        # Save pending siblings' detection state before the old setting is lost.
        for sibling in doc["rows"]:
            if (sibling is not row and sibling.get("source") and not sibling.get("take")
                    and not sibling.get("source_locale") and not sibling.get("held")
                    and sibling.get("issue") != "voice_pending"):
                sibling["language"] = sibling.get("detected_language", "auto")
    previous_locale = row.get("source_locale", doc["locale"])
    if (locale == "auto" and (previous_locale != "auto" or row.get("take")) and row.get("source")
            and ("source_locale" in data or row.get("issue") != "voice_pending")):
        row["language"] = row.get("detected_language", "auto")
    doc.update(locale=batch_locale,backend=selected)
    if override=="batch":
        row.pop("source_locale",None)
    else:
        row["source_locale"] = locale
    return locale,selected,voice,effect,direction


def same_take_inputs(row, before, i, locale, voice, effect, direction):
    # Compare the language actually used by the take, including inherited choices.
    if before.get("take"):
        resolved = row.get("detected_language") if locale=="auto" else locale
        same_language = bool(resolved and resolved!="auto" and resolved==before.get("language"))
    else:
        same_language = row.get("source_locale")==before.get("source_locale")
    return (row["source"]==before.get("source","") and row["target"]==before.get("target","")
                and same_language
                and voice==before.get("voice",i) and effect==before.get("effect","none")
                and direction==before.get("direction","auto"))


def save_edits(folder, doc, data):
    """Apply a complete set of tab edits without calling any speech model."""
    rows = doc["rows"]
    edits = data["edits"]
    if len(rows)!=doc["count"] or not isinstance(edits,list) or not 1<=len(edits)<=len(rows):
        raise ValueError("invalid_selection")
    fields = {"index","source","target","role","voice","direction","effect","source_locale"}
    seen, prompts, samples = set(), set(), set()
    for change in edits:
        if not isinstance(change,dict) or set(change)!=fields:
            raise ValueError("invalid_selection")
        i = change["index"]
        if type(i) is not int or not 0<=i<len(rows) or i in seen or rows[i].get("held"):
            raise ValueError("invalid_selection")
        seen.add(i)
        row = rows[i]
        before = row.copy()
        locale,_,voice,effect,direction = edit_fields(doc,i,dict(change,locale=data["locale"],backend=data["backend"]))
        if row["source"]!=before.get("source",""):
            prompts.add(i)
        if same_take_inputs(row,before,i,locale,voice,effect,direction):
            continue  # Role labels alone do not change the audio.
        if voice!=i:
            samples.add(voice)
        retire_take(row)
        row.update(voice=voice,effect=effect,direction=direction)
        if not row.get("source_error"):
            row["issue"] = ""
        if not row["source"]:
            row.pop("detected_language",None)
            row.pop("language",None)
        elif locale!="auto":
            row["language"] = locale
        elif row.get("detected_language"):
            row["language"] = row["detected_language"]
    # Resolve links after every edit so detaching a voice and clearing its text is atomic.
    cleared = {i for i in prompts if not rows[i].get("source")}
    if cleared and any(row.get("voice",i)!=i and row.get("voice") in cleared
                       for i,row in enumerate(rows)):
        raise ValueError("voice_in_use")
    for index in sorted(samples):
        voice_sample(folder,doc,index)
    queue_prompt_changes(rows,prompts)


def queue_prompt_changes(rows,prompts):
    linked = []
    for pos,other in enumerate(rows):
        voice = other.get("voice")
        if other.get("take") and voice in prompts and voice!=pos:
            queue_voice(other,voice)
            linked.append(dict(index=pos,row=other))
    return linked


def duplicate_key(setup,doc,i,ref,backend):
    # Only use a locally verified model selection. No cross-project/audio cache.
    if not hasattr(setup,"benchmark_target"):
        return None
    with setup.lock:
        candidate = setup.benchmark_target()
    if not candidate:
        return None
    _,digest,variant = candidate
    rows = doc["rows"]
    row = rows[i]
    previous = adjacent_index(rows,i)
    cue = None
    if previous is not None:
        before = rows[previous]
        cue = [before.get(k) for k in ("source_hash","source","target","language","role","direction")]
    inputs = [str(Path(row["path"]).parent),row["source_hash"],row["source"],row["target"],
              row.get("role"),row["language"],None if row["voice"]==i else row["voice"],
              cue,ref,backend,digest,variant]
    return digest,hashlib.sha256(json.dumps(inputs,sort_keys=True).encode()).digest()


def reuse_take(root,rows,index,entry,name):
    pos,digest = entry
    source = rows[pos]
    if source.get("take_hash")!=digest or not source.get("take") or source.get("issue"):
        return False
    try:
        raw = read(root,source,"take")
        if source.get("clean_file"):
            read(root,source,"clean")
    except (ValueError,OSError):
        return False
    # Keep a separate output per path. Never inherit a review or A/B decision.
    store(local_path(root,name),raw)
    row = rows[index]
    for field in ("delivery","window_ms","duration_ms","slot_ms","timing_review","contour",
                  "tempo","attempts","clean_file","clean_hash"):
        if field in source:
            row[field] = source[field]
    row.update(take=True,take_file=name,take_hash=digest,reused_from=pos,heard=source["heard"])
    return True


def batch_stage(server, stage):
    batch = getattr(server,"quick_batch",None)
    if batch and threading.current_thread() is batch.worker:
        with batch.lock:
            batch.status["stage"] = stage
            batch.stage_started = time.monotonic()


def process(server, root, doc, i, data, *, reuse=None):
    row = doc["rows"][i]
    disc = server.disc
    replacing = (data.get("action")=="process" and data.get("single_line") is True
                 and row.get("take"))
    before = row.copy() if replacing and data.get("edited_only") is True else None
    # Alternatives compare performances of the same line, even after another
    # clip changed the batch default. Preserve the inherited setting for edits.
    take_language = row.get("language") if data.get("action")=="alternate_take" else None
    locale,selected,voice,effect,direction = edit_fields(doc,i,data)
    if take_language:
        locale = take_language
    if before and same_take_inputs(row,before,i,locale,voice,effect,direction):
        return
    # Keep the reviewed take and its A/B history if fresh detection confirms
    # the original language and none of the other performance inputs changed.
    recognizing = replacing and (not row.get("source") or
                                 (locale=="auto" and not row.get("detected_language")))
    pending_take = row.copy() if before and recognizing and row.get("source") else None
    # Validate an explicit choice before retiring a take. Batch failures stay per clip.
    prompt = voice_sample(root,doc,voice) if voice!=i and "voice" in data else None
    backend = speech_backend(server, selected)
    scan = data.get("action")=="transcribe"
    translate = data.get("action")=="translate"
    doc.pop("translate_only",None)
    doc.pop("transcribe_only",None)
    if scan or translate:
        # Keep folder voice assignment for the render pass, once references exist.
        doc["translate_only" if translate else "transcribe_only"] = True
        row["issue"] = ""
    else:
        retire_take(row)
        row.update(voice=voice,effect=effect,direction=direction,backend=backend,issue="")
    row.pop("source_error",None)
    try:
        raw = read(root,row,"source")
        try:
            audio = decode_source(raw)
            row["source_ms"] = round((len(audio)-44)/32)
            if "channel_hint" not in row:
                balance = []
                row["channel_hint"] = channel_hint(audio,row["path"],balance=balance)
                if balance:
                    row["band_balance"] = balance
        except (ValueError,subprocess.CalledProcessError):
            row["source_error"] = True
            raise
        if not row["source"]:
            batch_stage(server,"recognize")
            row.pop("detected_language",None)
            row.pop("language",None)
            if locale == "auto":
                row["source"],detected = recognize_recording(disc,audio,locale)
                row["detected_language"] = locale = recording_locale(detected)
            else:
                row["source"] = recognize_recording(disc,audio,locale)
        elif locale == "auto":
            locale = row.get("detected_language",row.get("language","auto"))
            if locale == "auto" and row.get("language") == "auto":
                # Returning from a manual choice. Keep the edited transcript even on retry.
                batch_stage(server,"recognize")
                _, detected = recognize_recording(disc,audio,"auto")
                row["detected_language"] = locale = recording_locale(detected)
        row["language"] = locale
        if pending_take and same_take_inputs(row,before,i,locale,voice,effect,direction):
            row.clear()
            row.update(pending_take,language=locale,detected_language=locale)
            return
        recognizing = False
        if scan:
            return
        if not row["target"]:
            batch_stage(server,"translate")
            row["target"],_ = translated_line(disc,doc["rows"],i,audio,row["source"],locale,data)
        if translate:
            return
        batch_stage(server,"direction")
        speaker = voice_row(doc,voice)
        if not speaker.get("source"):
            raise ValueError("voice_review")
        # Optional translated anchors require the same consent as translating the line.
        if direction == "auto" and data.get("noncommercial") is True:
            ref = guided_reference(disc,audio,row["source"],row["target"],locale)
        else:
            ref = reference(audio,row["source"],locale)
        if voice != i:
            ref["voice_prompt"] = reference(prompt or voice_sample(root,doc,voice),speaker["source"])
        ref["window_ms"] = row["source_ms"]
        ref["direction"] = direction
        ref["effect"] = effect
        if data.get("action")=="alternate_take":
            ref["take_variant"] = row["take_variant"] = doc["revision"]
        name = f"Output/{doc['revision']}/{wav_path(row['path'])}"
        key = duplicate_key(server.model_setup,doc,i,ref,backend) if reuse is not None else None
        if key and key in reuse and reuse_take(root,doc["rows"],i,reuse[key],name):
            return
        def render(device):
            batch_stage(server,"synthesize")
            return render_preview(server,server.model_setup,row["target"],device,
                                  lambda: not server.retiring.is_set(),ref)
        take,status,row["backend"],fallback = render_with_device(server,selected,render,lambda: server.retiring.is_set())
        if fallback:
            row["cpu_fallback"] = True
        if status != 200:
            raise ValueError(take["error"])
        raw = base64.b64decode(take["audio"],validate=True)
        if effect!="none" and "clean_take" in take:
            clean = take["clean_take"]
            clean_name = f"Clean/{doc['revision']}/{wav_path(row['path'])}"
            store(local_path(root,clean_name),clean)
            row.update(clean_file=clean_name,clean_hash=hashlib.sha256(clean).hexdigest())
        store(local_path(root,name),raw)
        row.update(take=True,take_file=name,take_hash=hashlib.sha256(raw).hexdigest(),
                   delivery=take.get("delivery",direction))
        window = take.get("window_ms",ref["window_ms"])
        samples_ms = take["samples"]*1000
        row.update(window_ms=window,slot_ms=ref["window_ms"],
                   duration_ms=round(samples_ms/take["rate"]),
                   timing_review=abs(samples_ms-window*take["rate"]) > 80*take["rate"],
                   contour=take.get("contour",""))
        # These belong to the selected take, never infer them from the final WAV.
        for field in ("tempo","attempts"):
            if field in take:
                row[field] = take[field]
        from ..native.runtime import pause_shift
        shift = pause_shift(audio,raw)
        if shift:
            row.update(pause_shift_ms=shift,timing_review=True)
        if take["reached_limit"]:
            row["issue"] = "ending"
        else:
            batch_stage(server,"verify")
            check_pronunciation(disc,row,raw)
            if (key and not fallback and key[0]==take.get("model_sha256") and row.get("heard")
                    and not row.get("issue") and not row.get("timing_review")
                    and row.get("contour")!="unavailable" and not row.get("check_pending")):
                reuse[key] = i,row["take_hash"]
    except (ValueError,RuntimeError,ImportError,OSError,subprocess.SubprocessError) as error:
        row["issue"] = str(error) if str(error) in {
            "voice_review","voice_length","voice_language","no_speech","no_activity","digital_silence","speech_setup","translation","translation_consent","translation_length","translation_input",
            "unsupported_source",
            "model_not_ready","vulkan_unavailable","invalid_reference","invalid_spoken_text",
            "native_render_timeout","preview_unavailable","stale"} else "audio_error"
        if row["issue"]=="voice_review" and (recognizing or not row.get("source")):
            row["issue"]="transcript_review"
        if replacing and not row.get("take"):
            # No replacement audio was produced. Preserve the active take and
            # its A/B history on disk and let the client retry the same draft.
            raise ValueError(row["issue"]) from error


def change_effect(server,folder,doc,i,data):
    row = doc["rows"][i]
    effect = data.get("effect")
    if (effect not in ("none",*EFFECTS) or effect==row.get("effect","none")
            or row.get("held") or row.get("issue")=="ending" or not row.get("target")):
        raise ValueError("invalid_selection")
    if not row.get("take") or not row.get("take_hash") or row["take_hash"]!=data.get("take_hash"):
        raise ValueError("stale")
    current = read(folder,row,"take")
    if row.get("effect","none")=="none":
        clean = current
        row.update(clean_file=row["take_file"],clean_hash=row["take_hash"])
    elif row.get("clean_file") and row.get("clean_hash"):
        clean = read(folder,row,"clean")
    else:
        raise ValueError("invalid_selection")
    raw = effect_take(clean,effect)
    name = f"Output/{doc['revision']}/{wav_path(row['path'])}"
    store(local_path(folder,name),raw)
    row.update(effect=effect,take_file=name,take_hash=hashlib.sha256(raw).hexdigest())
    row.pop("retry_outcome",None)
    with server.disc.lock:
        check_pronunciation(server.disc,row,raw)


def change_take(server, folder, doc, i, data):
    row = doc["rows"][i]
    if (not row.get("take") or not row.get("source") or not row.get("target")
            or not row.get("take_hash") or data.get("take_hash")!=row["take_hash"]):
        raise ValueError("stale")
    read(folder,row,"take")
    current = take_state(row)
    if data["action"]=="swap_take":
        saved = row.get("previous_take")
        if (not isinstance(saved,dict) or saved!=take_state(saved)
                or not saved.get("take_file") or saved["take_file"]!=row.get("previous_file")
                or not saved.get("take_hash") or saved["take_hash"]!=row.get("previous_hash")):
            raise ValueError("stale")
        read(folder,row,"previous")
        for key in current:
            row.pop(key)
        row.update(saved)
        # Legacy alternates shared the effect of the active take.
        row.setdefault("effect",current.get("effect","none"))
        row.update(previous_file=current["take_file"],previous_hash=current["take_hash"])
    else:
        # Reuse the saved performance settings. Never take edits from this request.
        options = dict(action="alternate_take",backend=doc["backend"],locale=doc["locale"],
                       noncommercial=data.get("noncommercial") is True)
        with server.disc.lock:
            process(server,folder,doc,i,options)
        if not row.get("take"):
            raise ValueError("alternative_failed")
    row["previous_take"] = current
    row.pop("retry_outcome",None)


def retryable(row):
    return (row.get("issue")=="pronunciation_review" and reviewable(row)
            and not row.get("previous_file") and not row.get("take_variant")
            and not row.get("retry_outcome") and row.get("take_hash")!=row.get("reviewed_hash"))


def retry_priority(row):
    """Prioritize potential changes to spoken meaning. Recognition is advisory."""
    def quantities(text):
        return [v for v,_ in pronunciation_tokens(text or "")
                if any(c.isdecimal() for c in v) or v in "+-.,:/%‰€$£°"]
    negation = "recording" in negation_checks(row)
    numbers = quantities(row.get("target")) != quantities(row.get("heard"))
    return -(int(negation) + int(numbers))


def retry_pronunciation(server, folder, doc, i, data):
    row = doc["rows"][i]
    if not retryable(row):
        raise ValueError("invalid_selection")
    first = row.copy()
    try:
        change_take(server,folder,doc,i,dict(data,action="alternate_take"))
    except ValueError as exc:
        if str(exc)!="alternative_failed":
            raise
        row.clear()
        row.update(first,retry_outcome="failed")
        return
    if (row["take_hash"]!=first["take_hash"] and not row.get("issue")
            and row.get("heard") and not row.get("check_pending")
            and not row.get("timing_review") and row.get("contour")!="unavailable"):
        row["retry_outcome"] = "selected"
    else:
        candidate = take_state(row)
        row.clear()
        row.update(first,previous_file=candidate["take_file"],previous_hash=candidate["take_hash"],
                   previous_take=candidate,retry_outcome="retained")


def input_bytes(data):
    raw = base64.b64decode(data["audio"],validate=True)
    if not 0 < len(raw) <= 5*1024**2:
        raise ValueError("voice_length")
    return raw,hashlib.sha256(raw).hexdigest()


def store_input(folder,raw):
    relative = "Input/"+uuid.uuid4().hex
    store(local_path(folder,relative),raw)
    return relative


SETUP_ISSUES = ("vulkan_unavailable","speech_setup","model_not_ready","translation","translation_consent")


def fullscreen_active():
    # Windows notification state covers full-screen applications and presentations.
    if os.name!="nt":
        return None
    import ctypes
    state = ctypes.c_int()
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))==0:
            return state.value in (2,3,4) if 1<=state.value<=7 else None
    except (AttributeError,OSError):
        pass
    return None


class QuickBatch:
    """One explicit local run. The browser observes it without owning its lifetime."""
    def __init__(self):
        self.lock = threading.RLock()
        self.worker = None
        self.stop = threading.Event()
        self.status = {}

    def snapshot(self):
        with self.lock:
            status = dict(self.status)
            if status.get("stage"):
                status["stage_seconds"] = max(0,int(time.monotonic()-self.stage_started))
            return status

    def active(self):
        current = self.snapshot()
        return current if current.get("state")=="running" else None

    def close(self):
        with self.lock:
            self.stop.set()
            worker = self.worker
        if worker:
            worker.join()

    def control(self,server,data):
        with self.lock:
            op = data["action"]
            if op not in ("run_batch","pilot_batch","transcribe_batch","translate_batch"):
                if not self.status or data.get("run")!=self.status["run"] or data.get("id")!=self.status["id"]:
                    raise ValueError("stale")
                if op=="disable_fullscreen_pause":
                    if (self.status["state"]!="running" or self.stop.is_set()
                            or not self.status.get("waiting_desktop")):
                        raise ValueError("stale")
                    if "batch_preferences" in self.status:
                        prefs = dict(self.status["batch_preferences"])
                        prefs.pop("fullscreen_pause",None)
                        remember_batch(server,self.status["id"],self.status["revision"],prefs)
                        self.status["batch_preferences"] = prefs
                    self.status.update(fullscreen_pause=False,waiting_desktop=False,desktop_unknown=False)
                if op=="stop_batch":
                    self.stop.set()
                return self.snapshot()
            if self.active() or server.retiring.is_set():
                raise ValueError("batch_busy")
            locale,backend = batch_options(data)
            doc = action(server,dict(action="open",id=data["id"]))
            if (doc["id"]!=data["id"] or type(data.get("revision")) is not int
                    or data["revision"]!=doc["revision"]):
                raise ValueError("stale")
            if len(doc["rows"])!=doc["count"]:
                raise ValueError("incomplete")
            pilot = None
            if op=="pilot_batch":
                pilot = data.get("indices")
                if (not isinstance(pilot,list) or not 1<=len(pilot)<=3
                        or any(type(i) is not int or not 0<=i<doc["count"] for i in pilot)
                        or len(set(pilot))!=len(pilot)):
                    raise ValueError("invalid_selection")
                selected = [doc["rows"][i] for i in pilot]
                if (any(r.get("held") or r.get("take") or r.get("source_error")
                        or not r.get("source","").strip() or not r.get("target","").strip()
                        for r in selected)
                        or len({r.get("role","") for r in selected})!=1):
                    raise ValueError("invalid_selection")
            scan = op=="transcribe_batch"
            translate = op=="translate_batch"
            remember = data.get("remember_options") is True
            prefs = batch_preferences(data if remember or op=="run_batch" else {})
            retry = op == "run_batch" and prefs.get("retry_pronunciation") is True
            limit = prefs.get("retry_limit") if retry else None
            options = dict(locale=locale,backend=backend,noncommercial=not scan and data.get("noncommercial") is True)
            owner = getattr(server,"lifecycle",None)
            if owner and not owner.enter():
                raise ValueError("batch_busy")
            self.stop.clear()
            self.status = dict(id=doc["id"],run=uuid.uuid4().hex,state="running",
                               revision=doc["revision"],total=doc["count"],index=0,transcribe_only=scan,
                               translate_only=translate,
                               fullscreen_pause=data.get("fullscreen_pause") is True,
                               reuse_exact=op=="run_batch" and data.get("reuse_exact") is True,
                               retry_pronunciation=retry,retry_limit=limit,retries_used=0)
            if pilot:
                self.status.update(pilot=list(pilot),total=len(pilot))
            try:
                if remember:
                    remember_batch(server,doc["id"],doc["revision"],prefs)
                    self.status["batch_preferences"] = prefs
                check = None
                if not (scan or translate) and any(not row.get("held") and (
                        not row.get("take") or (self.status["retry_pronunciation"] and retryable(row)))
                        for row in doc["rows"]):
                    check = getattr(server.model_setup,"restore_check",None)
                self.status["checking_model"] = bool(check and check.is_alive())
                self.worker = threading.Thread(target=self._run,args=(server,doc,options,owner,check),
                                               name="SAID quick audio",daemon=False)
                self.worker.start()
            except BaseException:
                self.worker = None
                self.status = {}
                if owner:
                    owner.leave()
                raise
            return dict(self.status)

    def _run(self,server,doc,options,owner,model_check=None):
        def stopping():
            return self.stop.is_set() or server.retiring.is_set() or (owner and owner.closing)
        def wait_for_desktop():
            if self.status["fullscreen_pause"]:
                while not stopping():
                    busy = fullscreen_active()
                    with self.lock:
                        if not self.status["fullscreen_pause"]:
                            break
                        self.status["waiting_desktop"] = busy is not False
                        self.status["desktop_unknown"] = busy is None
                    if busy is False:
                        break
                    self.stop.wait(2)
            return not stopping()

        result = {"state":"failed"}
        try:
            if model_check:
                from ..core.model_setup import wait_for_model_check
                wait_for_model_check(model_check,stopping)
                with self.lock:
                    self.status["checking_model"] = False
                if stopping():
                    result = {"state":"stopped"}
                    return
            scan = self.status["transcribe_only"]
            translate = self.status["translate_only"]
            retry = self.status["retry_pronunciation"]
            limit = self.status["retry_limit"]

            def try_alternative(index):
                nonlocal doc
                row = doc["rows"][index]
                with self.lock:
                    self.status.update(index=index,path=row["path"],retrying=True)
                if not wait_for_desktop():
                    return False
                batch_stage(server,"prepare")
                doc = action(server,dict(action="retry_take",id=doc["id"],index=index,
                    revision=doc["revision"],take_hash=row["take_hash"],**options))
                with self.lock:
                    self.status.update(revision=doc["revision"],retrying=False)
                    self.status["retries_used"] += 1
                return True

            reuse = {} if self.status["reuse_exact"] else None
            with recording_batch():
                pilot = self.status.get("pilot")
                for position,index in enumerate(pilot or range(doc["count"])):
                    if stopping():
                        result = {"state":"stopped"}
                        return
                    row = doc["rows"][index]
                    check = row.get("take") and (row.get("check_pending") or row.get("issue")=="speech_setup")
                    if (scan or translate) and (row.get("take") or row.get("target" if translate else "source")):
                        continue
                    if row.get("held"):
                        continue
                    if not row.get("take") or check:
                        with self.lock:
                            self.status.update(index=position,path=row["path"],retrying=False)
                        op = ("transcribe" if scan else "translate" if translate else
                              "check_take" if check else "process")
                        if not wait_for_desktop():
                            result = {"state":"stopped"}
                            return
                        batch_stage(server,"verify" if check else "prepare")
                        doc = action(server,dict(action=op,
                            id=doc["id"],revision=doc["revision"],index=index,single_line=bool(pilot),**options),reuse=reuse)
                        with self.lock:
                            self.status["revision"] = doc["revision"]
                    elif not (retry and limit is None and retryable(row)):
                        continue
                    if retry and limit is None and retryable(doc["rows"][index]):
                        if not try_alternative(index):
                            result = {"state":"stopped"}
                            return
                    if doc["rows"][index].get("issue") in SETUP_ISSUES:
                        result = {"state":"paused"}
                        return
                if limit is not None and not stopping():
                    # Finish first takes before spending a limited budget. Stable ties follow input order.
                    indices = [i for i,row in enumerate(doc["rows"]) if retryable(row)]
                    indices.sort(key=lambda i: retry_priority(doc["rows"][i]))
                    with self.lock:
                        self.status["retry_candidates"] = len(indices)
                    for index in indices[:limit]:
                        if stopping() or not try_alternative(index):
                            result = {"state":"stopped"}
                            return
            if stopping():
                result = {"state":"stopped"}
            elif pilot:
                result = {"state":"sampled"}
            elif scan or translate:
                result = {"state":"translated" if translate else "transcribed"}
            elif all(row.get("take") for row in doc["rows"]):
                if not wait_for_desktop():
                    result = {"state":"stopped"}
                    return
                with self.lock:
                    self.status["exporting"] = True
                result = dict(state="finished",export=action(server,dict(
                    action="export",id=doc["id"],revision=doc["revision"])))
            else:
                result = {"state":"review"}
        except Exception as exc:
            result = dict(state="failed",error=error_code(exc))
        finally:
            with self.lock:
                self.status.pop("stage",None)
                self.status.update(result,waiting_desktop=False,desktop_unknown=False)
            if owner:
                owner.leave()


def voice_selection(doc):
    rows = doc["rows"]
    paused = doc.get("resume_line") if doc.get("resume_voices") else None
    if type(paused) is not int or not 0<=paused<len(rows):
        paused = None
    role = doc.get("pending_voice_role")
    if paused is not None and doc.get("resume_voices")=="role":
        role = rows[paused].get("role")
    indices = [pos for pos,row in enumerate(rows)
               if not row.get("held") and (not role or row.get("role")==role)
               and (pos==paused or (not row.get("take") and row.get("issue")=="voice_pending"
                                    and (paused is None or pos>paused)))]
    return role,indices


def retry_inputs(doc):
    rows = doc["rows"]
    role,indices = voice_selection(doc)
    if not doc.get("resume_voices") and not doc.get("pending_voice_role"):
        indices = [doc["resume_line"]]
    # A changed reference transcript can change a take without touching its row.
    refs = {rows[i].get("voice",i) for i in indices}
    def performance(i):
        saved = rows[i].copy()
        # Dismissing a listening hint does not change the audio. Once a voice
        # is fixed, labels only affect retries scoped to a particular role.
        saved.pop("dry_choice",None)
        if not role and "voice" in saved:
            saved.pop("role",None)
        return i,saved
    return (doc.get("locale"),doc.get("backend"),role,
            [performance(i) for i in indices],
            {i:(voice_row(doc,i).get("source_hash"),voice_row(doc,i).get("source")) for i in refs})


def change_terms(doc, data):
    # Vocabulary affects review only. Audio revisions and export locations stay valid.
    version = doc.get("terms_revision",0)
    if type(data.get("terms_revision")) is not int or data["terms_revision"]!=version:
        raise ValueError("stale")
    entries = doc.get("terms",[]).copy()
    incoming = data.get("terms") if data["action"]=="import_terms" else [data.get("term")]
    if not isinstance(incoming,list) or not 1<=len(incoming)<=128:
        raise ValueError("invalid_selection")
    for term in incoming:
        if (not isinstance(term,dict) or set(term)!={"language","source","target"}
                or term["language"] not in SOURCE_LANGUAGES
                or any(not isinstance(term[k],str) or not term[k].isprintable()
                       or not 1<=len(term[k].strip())<=80 for k in ("source","target"))):
            raise ValueError("invalid_selection")
        term = {k:unicodedata.normalize("NFC",v.strip()) for k,v in term.items()}
        if data["action"]=="remove_term":
            if term not in entries:
                raise ValueError("stale")
            entries.remove(term)
        else:
            if len(entries)>=128 or any(t["language"]==term["language"] and
                    t["source"].casefold()==term["source"].casefold() for t in entries):
                raise ValueError("invalid_selection")
            entries.append(term)
    doc.update(terms=entries,terms_revision=version+1)


def term_hints(terms, row):
    if not terms or row.get("held") or row.get("source_error") or not row.get("source"):
        return []
    from ..core.bible import _contains
    source = unicodedata.normalize("NFC",row["source"])
    target = unicodedata.normalize("NFC",row.get("target") or "")
    # Cheap rejection for ASCII pairs only. Unicode matching stays with the Bible.
    plain = source.lower() if source.isascii() else None
    return [i for i,t in enumerate(terms) if t["language"]==row.get("language")
            and (plain is None or not t["source"].isascii() or t["source"].lower() in plain)
            and _contains(source,t["source"]) and not _contains(target,t["target"])]


def compact_change(doc, position, linked):
    key,rows = doc["id"],doc["rows"]
    return dict(id=key,revision=doc["revision"],index=position,row=rows[position],
                **({"terms":doc["terms"],"terms_revision":doc["terms_revision"]} if "terms" in doc else {}),
                **({"folder_defaults":folder_defaults(doc)} if doc.get("folder_voice") and len(rows)==doc["count"] else {}),
                locale=doc.get("locale","auto"),backend=doc.get("backend","cpu"),linked=linked,
                resume_line=doc.get("resume_line"),resume_voices=doc.get("resume_voices"),
                pending_voice_role=doc.get("pending_voice_role"),
                review_anchor=doc.get("review_anchor"))


def action(server, data, *, reuse=None):
    root = plain(Path(server.disc.output)/"QuickAudio")
    op = data["action"]
    batch = getattr(server,"quick_batch",None)
    if batch and op in ("run_batch","pilot_batch","transcribe_batch","translate_batch","batch_status","stop_batch","disable_fullscreen_pause"):
        return batch.control(server,data)
    if op == "list":
        projects = []
        unfinished = {}
        text_modes = {}
        completed_text = {}
        voice_changes = {}
        reviews = {}
        term_counts = {}
        for folder in root.glob("*"):
            if not re.fullmatch("[a-f0-9]{32}",folder.name):
                continue
            try:
                path = local_path(folder,"project.json")
                if not path.is_file():
                    continue
                stamp = path.stat()
                label = folder.name
                if stamp.st_size <= MAX_LIST_RECEIPT_BYTES:
                    saved = read_json(path)
                    rows = saved["rows"]
                    if saved.get("terms"):
                        term_counts[folder.name] = len(saved["terms"])
                    if rows or saved.get("selection"):
                        name = clip_path((rows or saved["selection"])[0]["path"])
                        field = "take"
                        if saved.get("translate_only") or saved.get("transcribe_only"):
                            field = "target" if saved.get("translate_only") else "source"
                            text_modes[folder.name] = field
                        done = sum(bool(row.get(field)) for row in rows)
                        label = f"{name} · {done}/{saved['count']} · {folder.name[:6]}"
                        if (field!="take" and len(rows)==saved["count"] and done
                                and all(row.get("held") or (row.get(field) and not row.get("issue")
                                        and not row.get("check_pending")) for row in rows)
                                and any(not row.get("held") and not row.get("take") for row in rows)):
                            completed_text[folder.name] = sum(bool(row.get("held")) for row in rows)
                        elif len(rows)<saved["count"] or any(
                                not row.get("held") and (not row.get("take") or row.get("check_pending")
                                or row.get("issue")=="speech_setup") for row in rows):
                            unfinished[folder.name] = max(0,saved['count']-len(rows))
                            if len(rows)==saved["count"]:
                                role,indices = voice_selection(saved)
                                if indices:
                                    voice_changes[folder.name] = dict(count=len(indices),role=role)
                        else:
                            # Completed renders can still need human review after restart.
                            count = sum(1 for row in rows if not row.get("held")
                                and not (row.get("take_hash") and row.get("reviewed_hash")==row["take_hash"]
                                         and reviewable(row)) and (
                                row.get("issue") or row.get("timing_review") or row.get("contour")=="unavailable"))
                            if count:
                                reviews[folder.name] = count
                projects.append((stamp.st_mtime_ns,folder.name,label))
            except (OSError,ValueError,TypeError,KeyError,AttributeError):
                projects.append((0,folder.name,folder.name))
        projects.sort(reverse=True)
        incomplete = [dict(id=key,missing=unfinished[key]) for _,key,_ in projects if key in unfinished]
        pending = [dict(id=key,count=reviews[key]) for _,key,_ in projects if key in reviews]
        from ..dialogue.nemo_asr import LANGUAGES
        status = batch.snapshot() if batch else {}
        last = None
        if status.get("state")=="finished" and status["id"] not in unfinished:
            last = dict(id=status["id"],revision=status["revision"],folder=status["export"]["folder"])
        return {"sample_copy":True,"project_terms":True,"term_counts":term_counts,"translation_preview":True,"following_preview":True,"save_edits":True,"preview_edits":True,"script_sheet":True,"retry_pronunciation":bool(batch),"retry_limit":bool(batch),"remember_options":bool(batch),"alternate_take":True,"change_effect":True,"review_channel":True,"label_roles":True,"fullscreen_pause":bool(batch) and fullscreen_active() is not None,"reuse_exact":bool(batch),"language_holds":True,"corrected_holds":True,"keep_unknown":True,"server_batch":bool(batch),"pilot_batch":bool(batch),"transcribe_batch":bool(batch),"translate_batch":bool(batch),"active":status if status.get("state")=="running" else None,
                "last_export":last,"text_modes":text_modes,
                "completed_text":[dict(id=key,held=completed_text[key]) for _,key,_ in projects if key in completed_text],
                "review_batch":pending[0] if pending else None,"review_batches":pending,
                "max_clips":MAX_CLIPS,"ids":[key for _,key,_ in projects],"labels":{key:label for _,key,label in projects},
                "voice_changes":voice_changes,
                "unfinished":incomplete[0]["id"] if incomplete else None,"unfinished_batches":incomplete,
                "source_languages":list(SOURCE_LANGUAGES),"parakeet_languages":sorted(LANGUAGES)}
    if op == "create":
        if type(data["count"]) is not int or not 1 <= data["count"] <= MAX_CLIPS:
            raise ValueError("invalid_count")
        locale, backend = batch_options(data)
        selection = selection_plan(data["selection"],data["count"]) if "selection" in data else None
        intake = selection_counts(data["excluded"],data["count"]) if "excluded" in data else None
        stage = data.get("text_stage")
        if stage not in (None,"transcribe","translate") or (stage and not batch):
            raise ValueError("invalid_selection")
        prefs = batch_preferences(data) if data.get("remember_options") is True else {}
        key = uuid.uuid4().hex
        folder = local_path(root,key)
        folder.mkdir(parents=True)
        doc = dict(id=key,written_at=now(),count=data["count"],locale=locale,backend=backend,revision=0,rows=[],output=str(folder/"Output"),
                   folder_roles=data.get("folder_roles") is True)
        if prefs:
            doc["batch_preferences"] = prefs
        if stage:
            doc[stage+"_only"] = True
        if doc["folder_roles"] and data.get("folder_voice") is True:
            doc["folder_voice"] = True
        if intake is not None:
            doc["intake"] = intake
        if selection is not None:
            doc["selection"] = selection
        write_receipt(folder/"project.json",doc,create_only=True)
        return doc
    key = data["id"]
    if not re.fullmatch("[a-f0-9]{32}",key):
        raise ValueError("invalid_id")
    folder = local_path(root,key)
    path = local_path(folder,"project.json")
    if not path.is_file():
        raise ValueError("invalid_id")
    if op=="copy_voice":
        # Read the selected original under its own lock first. Never hold two project locks.
        origin = data.get("origin")
        if not isinstance(origin,str) or origin==key or not re.fullmatch("[a-f0-9]{32}",origin):
            raise ValueError("invalid_selection")
        sample = action(server,dict(action="preview_voice",id=origin,index=data.get("index"),
                                    revision=data.get("origin_revision")))
        if sample["token"]!=data.get("token"):
            raise ValueError("stale")
    with project_lock(folder,"quick-audio",write_status=False):
        doc = json.loads(path.read_bytes())
        rows = doc["rows"]
        if op == "revision":
            return {"id":key,"revision":doc["revision"]}
        if op == "open":
            return doc
        if op=="voice_list":
            return dict(id=key,revision=doc["revision"],voices=[
                dict(index=i,role=row.get("role",""),path=row["path"])
                for i,row in enumerate(rows) if row.get("source") and not row.get("held")
                and not row.get("source_error")])
        if op=="preview_voice":
            i = data.get("index")
            if type(data.get("revision")) is not int or data["revision"]!=doc["revision"]:
                raise ValueError("stale")
            if type(i) is not int or not 0<=i<len(rows) or rows[i].get("held"):
                raise ValueError("invalid_selection")
            raw = voice_sample(folder,doc,i)
            text = rows[i]["source"]
            role = rows[i].get("role","")
            digest = hashlib.sha256(raw).hexdigest()
            token = hashlib.sha256(json.dumps([key,i,doc["revision"],text,role,digest]).encode()).hexdigest()
            return dict(audio=base64.b64encode(raw).decode(),source=text,role=role,token=token)
        if op == "read_terms":
            return {"id":key,"terms":doc.get("terms",[])}
        if batch and threading.current_thread() is not batch.worker:
            active = batch.active()
            if active and active["id"]==key:
                raise ValueError("batch_busy")
        linked = []
        if data.get("revision") != doc["revision"]:
            raise ValueError("stale")
        if ((data.get("compact") is True or op=="preview_translation") and "terms_revision" in data
                and data["terms_revision"]!=doc.get("terms_revision",0)):
            raise ValueError("stale")
        if op=="copy_voice":
            samples = doc.setdefault("samples",[])
            if (type(data.get("sample_count")) is not int or data["sample_count"]!=len(samples)
                    or len(rows)!=doc["count"] or len(samples)>=32):
                raise ValueError("stale")
            raw,digest = input_bytes(sample)
            if any(s["source_hash"]==digest and s["source"]==sample["source"] for s in samples):
                raise ValueError("duplicate")
            samples.append(dict(source=sample["source"],role=sample["role"],
                                source_hash=digest,source_file=store_input(folder,raw)))
            write_receipt(path,doc,full_snapshot=True,replace_wait=0.25)
            return doc
        if op in ("add_term","remove_term","import_terms"):
            if len(rows)!=doc["count"] or type(data.get("revision")) is not int:
                raise ValueError("invalid_selection")
            change_terms(doc,data)
            write_receipt(path,doc,full_snapshot=True,replace_wait=0.25)
            return doc
        request_id = data.get("render_request")
        if request_id is not None and (op not in ("process","recover_render")
                or not isinstance(request_id,str) or not re.fullmatch(r"[a-f0-9]{32}",request_id)):
            raise ValueError("invalid_selection")
        if op=="recover_render":
            saved = doc.get("last_render")
            if (not saved or saved["request"]!=request_id or saved["index"]!=data.get("index")
                    or saved["revision"]!=doc["revision"]):
                raise ValueError("stale")
            return compact_change(doc,saved["index"],[dict(index=j,row=rows[j]) for j in saved["linked"]])
        if op == "verify_export":
            count = data.get("count")
            if type(count) is not int:
                raise ValueError("incomplete")
            return export_batch(folder,doc,partial_count=None if count==doc["count"] else count,
                                verify_only=True,allow_missing=data.get("allow_missing") is True)
        if op == "export_partial":
            if type(data.get("count")) is not int:
                raise ValueError("incomplete")
            return export_batch(folder,doc,partial_count=data["count"])
        if op == "export":
            return export_batch(folder,doc)
        retry = None
        if (op in ("set_review","set_hold","save_edits","apply_script","repair","label_roles","review_channel")
                and ("resume_line" in doc or doc.get("pending_voice_role"))):
            retry = retry_inputs(doc)
        if op in ("script_sheet","preview_script","apply_script"):
            if len(rows)!=doc["count"]:
                raise ValueError("incomplete")
            if op=="script_sheet":
                return {"sheet":script_sheet(doc)}
            try:
                preview = import_script(doc,data["sheet"])
            except (csv.Error,UnicodeError):
                raise ValueError("invalid_sheet") from None
            if op=="preview_script":
                return preview
            if not preview["edited"] or data.get("token")!=preview["token"]:
                raise ValueError("stale")
        elif op in ("save_edits","preview_edits"):
            existing = [i for i,row in enumerate(rows) if row.get("take")] if op=="preview_edits" else None
            save_edits(folder,doc,data)
            if existing is not None:
                # The document was read under the project lock. Discard these in-memory edits.
                return dict(id=key,revision=doc["revision"],
                            affected=[i for i in existing if not rows[i].get("take")])
        elif op == "label_roles":
            # A label alone must never retire a take or materialize an implicit voice.
            indices = data.get("indices")
            role = role_name(data.get("role"))
            if (not role or len(rows)!=doc["count"] or not isinstance(indices,list)
                    or not 1<=len(indices)<=len(rows)
                    or any(type(i) is not int or not 0<=i<len(rows) or rows[i].get("role")
                           or rows[i].get("held") or rows[i].get("source_error") for i in indices)
                    or len(set(indices))!=len(indices)):
                raise ValueError("invalid_selection")
            for i in indices:
                rows[i]["role"] = role
        elif op == "language_holds":
            if len(rows)!=doc["count"]:
                raise ValueError("incomplete")
            set_language_holds(rows,data["language"],data["count"],keep_unknown=data.get("keep_unknown",False),
                               selection=data.get("selection"))
        elif op == "add":
            name = clip_path(data["path"])
            if len(rows)>=doc["count"] or any(x["path"].casefold()==name.casefold() for x in rows):
                raise ValueError("duplicate")
            raw,digest = input_bytes(data)
            if "selection" in doc and doc["selection"][len(rows)]!={"path":name,"source_hash":digest}:
                raise ValueError("selection_changed")
            relative = store_input(folder,raw)
            role = Path(name).parent.name if doc.get("folder_roles") else ""
            rows.append(dict(path=name,source_file=relative,source_hash=digest,
                             role=role if len(role)<=80 and role.isprintable() else ""))
        else:
            i = data["index"]
            if op=="listen" and data["kind"]=="sample":
                if type(i) is not int or i<doc["count"]:
                    raise ValueError("invalid_index")
                return {"audio":base64.b64encode(voice_sample(folder,doc,i)).decode()}
            if type(i) is not int or not 0 <= i < len(rows):
                raise ValueError("invalid_index")
            if op == "listen" and data["kind"] in ("source","take","previous"):
                raw = read(folder,rows[i],data["kind"])
                return {"audio":base64.b64encode(decode(raw) if data["kind"]=="source" else raw).decode()}
            if len(rows)!=doc["count"]:
                raise ValueError("incomplete")
            if op == "preview_translation":
                row = rows[i]
                source = data["source"]
                if (row.get("held") or row.get("source_error") or not isinstance(source,str)
                        or not source.strip() or len(source)>400):
                    raise ValueError("invalid_selection")
                locale = batch_options(data)[0]
                if locale == "auto":
                    locale = row.get("detected_language", "auto")
                # A nonempty draft never invokes recognition. Do not edit the receipt.
                context = data.get("context",True)
                if type(context) is not bool or type(data.get("following",False)) is not bool:
                    raise ValueError("invalid_selection")
                if "context_draft" in data:
                    draft = data["context_draft"]
                    pos = adjacent_index(rows,i)
                    if (not context or pos is None or not isinstance(draft,dict)
                            or type(draft.get("index")) is not int or draft["index"]!=pos
                            or rows[pos].get("source_error") or rows[pos].get("language")!=locale
                            or any(not isinstance(draft.get(k),str) or not draft[k].strip()
                                   or len(draft[k])>400 for k in ("source","target"))):
                        raise ValueError("invalid_selection")
                    rows = rows.copy()
                    rows[pos] = dict(rows[pos],source=draft["source"].strip(),target=draft["target"].strip())
                comparison = {}
                with server.disc.lock:
                    target,previous = translated_line(server.disc,rows,i,None,source.strip(),locale,data,
                                                       context=context,comparison=comparison)
                preview = dict(id=key,index=i,revision=doc["revision"],target=target,previous=previous,
                               **comparison)
                warnings = [k for k in ("target","standalone","with_following") if k in preview
                            and negation_checks(dict(source=source,language=locale,target=preview[k]))]
                if warnings:
                    preview["negation_checks"] = warnings
                if doc.get("terms"):
                    preview["term_hints"] = {k:term_hints(doc["terms"],dict(source=source,language=locale,target=preview[k]))
                                             for k in ("target","standalone","with_following") if k in preview}
                return preview
            voice_scope = data.get("voice_scope")
            if voice_scope is not None and (
                    voice_scope not in ("queued","role") or op not in ("process","check_take")
                    or data.get("single_line") is not True
                    or not (rows[i].get("issue")=="voice_pending" or
                            (doc.get("resume_line")==i and doc.get("resume_voices")==voice_scope))):
                raise ValueError("invalid_selection")
            old_prompt = (rows[i].get("source_hash"),rows[i].get("source"))
            if op == "set_hold":
                held = data["held"]
                row = rows[i]
                if (type(held) is not bool or held == row.get("held",False) or row.get("take")
                        or (held and any(pos!=i and other.get("voice")==i
                                        for pos,other in enumerate(rows)))):
                    raise ValueError("invalid_selection")
                if held:
                    row["held"] = True
                else:
                    row.pop("held")
                    row.pop("held_for_language",None)
            elif rows[i].get("held"):
                raise ValueError("invalid_selection")
            elif op=="retry_take":
                if not batch or threading.current_thread() is not batch.worker:
                    raise ValueError("invalid_selection")
                retry_pronunciation(server,folder,doc,i,data)
            elif op=="review_channel":
                row = rows[i]
                keep = data.get("keep_dry")
                if (type(keep) is not bool or not row.get("channel_hint") or not row.get("source")
                        or row.get("held") or row.get("source_error") or row.get("effect","none")!="none"
                        or keep==(row.get("dry_choice")==row["source_hash"])):
                    raise ValueError("invalid_selection")
                if data.get("source_hash")!=row["source_hash"]:
                    raise ValueError("stale")
                if keep:
                    read(folder,row,"source")
                    row["dry_choice"] = row["source_hash"]
                else:
                    row.pop("dry_choice")
            elif op=="change_effect":
                change_effect(server,folder,doc,i,data)
            elif op in ("alternate_take","swap_take"):
                change_take(server,folder,doc,i,data)
            elif op == "set_review":
                row = rows[i]
                mark = data.get("reviewed")
                if (type(mark) is not bool or not reviewable(row) or not row.get("take_hash")
                        or data.get("take_hash")!=row["take_hash"]
                        or mark==(row.get("reviewed_hash")==row["take_hash"])):
                    raise ValueError("invalid_selection")
                if mark:
                    read(folder,row,"take")
                    row["reviewed_hash"] = row["take_hash"]
                else:
                    row.pop("reviewed_hash")
                doc["review_anchor"] = {"index":i,"take_hash":row["take_hash"]}
            elif op == "role_voice":
                assign_role_voice(folder,doc,i,data["role"])
            elif op == "repair":
                row = rows[i]
                if not row.get("source_error") or row.get("take"):
                    raise ValueError("invalid_selection")
                # Verify both originals before changing this one reference.
                read(folder,row,"source")
                raw,digest = input_bytes(data)
                decode_source(raw)
                relative = store_input(folder,raw)
                row.setdefault("original_file",row["source_file"])
                row.setdefault("original_hash",row["source_hash"])
                row.update(source_file=relative,source_hash=digest,issue="")
                row.pop("source_ms",None)
                row.pop("channel_hint",None)
                row.pop("band_balance",None)
                row.pop("dry_choice",None)
                row.pop("source_error")
            elif op == "check_take":
                row = rows[i]
                if not row.get("take") or not (row.get("check_pending") or row.get("issue")=="speech_setup"):
                    raise ValueError("invalid_selection")
                raw = read(folder,row,"take")
                with server.disc.lock:
                    check_pronunciation(server.disc,row,raw)
            elif op in ("process","transcribe","translate"):
                if op!="process" and (not batch or threading.current_thread() is not batch.worker
                                       or rows[i].get("take") or rows[i].get("target" if op=="translate" else "source")):
                    raise ValueError("invalid_selection")
                pilot = batch and threading.current_thread() is batch.worker and batch.status.get("pilot")
                if pilot and data["locale"]!=doc["locale"]:
                    # Keep the pilot language on this line for setup retries, without
                    # changing detection or explicit choices elsewhere in the batch.
                    data = dict(data,locale=doc["locale"],
                                source_locale=rows[i].get("source_locale",data["locale"]))
                with server.disc.lock:
                    if reuse is None:
                        process(server,folder,doc,i,data)
                    else:
                        process(server,folder,doc,i,data,reuse=reuse)
                if pilot:
                    # Commit the selection with the first result, including setup pauses.
                    doc["last_pilot"] = list(batch.status["pilot"])
            else:
                raise ValueError("incomplete")
            # Other takes use this clip's original PCM and transcript, never its translation.
            if old_prompt != (rows[i].get("source_hash"),rows[i].get("source")):
                linked = queue_prompt_changes(rows,{i})
        # Preserve a paused selection across independent edits, never consent.
        if retry is None or retry!=retry_inputs(doc):
            doc.pop("resume_line",None)
            doc.pop("resume_voices",None)
            doc.pop("pending_voice_role",None)
        if op=="role_voice" or (op in ("process","check_take") and voice_scope=="role"):
            role = rows[i].get("role")
            if role and any(row.get("role")==role and row.get("issue")=="voice_pending"
                            and not row.get("held") and not row.get("take") for row in rows):
                doc["pending_voice_role"] = role
        if (op in ("process","check_take") and data.get("single_line") is True
                and rows[i].get("issue") in SETUP_ISSUES):
            doc["resume_line"] = i
            if voice_scope:
                doc["resume_voices"] = voice_scope
        if len(rows)==doc["count"]:
            doc.pop("selection",None)
        doc["revision"] += 1
        doc.pop("last_render",None)
        if op=="process" and request_id:
            doc["last_render"] = dict(request=request_id,index=i,revision=doc["revision"],
                                      linked=[entry["index"] for entry in linked])
        # A concurrent batch listing may briefly hold the receipt on Windows.
        # Retry the atomic replacement only, never the upload or render.
        write_receipt(path,doc,full_snapshot=True,replace_wait=0.25)
        if data.get("compact") is True and op in ("add","process","check_take","repair","set_hold","set_review","alternate_take","swap_take","change_effect","review_channel"):
            position = len(rows)-1 if op=="add" else i
            return compact_change(doc,position,linked)
        return doc


def negation_checks(row):
    """Flag visible cue changes only. A paraphrase or ASR error can change them."""
    if row.get("held") or row.get("source_error") or not row.get("target"):
        return []
    from .bible_labels import has_negation_mark
    target = has_negation_mark(row["target"],"de")
    if target is None:
        return []
    checks = []
    original = has_negation_mark(row.get("source"),row.get("language"))
    if original is not None and original != target:
        checks.append("translation")
    if row.get("take") and not row.get("check_pending"):
        heard = has_negation_mark(row.get("heard"),"de")
        if heard is not None and heard != target:
            checks.append("recording")
    return checks


def review_wording(result):
    # Derive hints only on outgoing rows, including compact edits and linked changes.
    # Never store them in the project or carry them across take swaps.
    terms = result.get("terms")
    matches = {}
    def annotate(row):
        row.pop("term_hints",None)
        if terms and not row.get("held") and not row.get("source_error"):
            key = row.get("language"),row.get("source"),row.get("target")
            if key not in matches:
                matches[key] = term_hints(terms,row)
            if matches[key]:
                row["term_hints"] = matches[key]
        row.pop("negation_checks",None)
        checks = negation_checks(row)
        if checks:
            row["negation_checks"] = checks
    if "revision" in result and "count" in result:
        for row in result.get("rows",()):
            annotate(row)
    if "row" in result and "index" in result:
        annotate(result["row"])
        for change in result.get("linked",()):
            annotate(change["row"])


def handle(handler, data):
    try:
        result = action(handler.server,data)
        review_wording(result)
        if result.get("folder_voice") and "rows" in result and len(result["rows"])==result["count"]:
            result["folder_defaults"] = folder_defaults(result)
    except VoiceSampleError as exc:
        return handler.json(dict(error="voice_review",sample_index=exc.index,missing_text=exc.missing_text),409)
    except SelectionConflict as exc:
        return handler.json(dict(error=str(exc),invalid=exc.invalid,duplicates=exc.duplicates),409)
    except SheetError as exc:
        return handler.json({"error":error_code(exc),"line":exc.line},409)
    except (KeyError,ValueError,TypeError,OSError,JobLockedError,subprocess.SubprocessError) as exc:
        return handler.json({"error":error_code(exc)},409)
    return handler.json(result)


def error_code(exc):
    return str(exc) if str(exc) in {"voice_review","translation","translation_consent","voice_language","translation_length","translation_input","unsupported_source","duplicate","stale","invalid_sheet","voice_length","digital_silence","invalid_path","incomplete",
        "speech_setup","transcript_review","no_activity","no_speech","audio_error",
        "model_not_ready","vulkan_unavailable","invalid_reference","invalid_spoken_text",
        "native_render_timeout","preview_unavailable",
        "selection_changed","voice_in_use","alternative_failed","batch_busy","export_changed","export_space","export_collision"} else "audio_unavailable"
