"""PC sound packages. Only the replacement travels in the downloadable archive."""
import io
import json
import re
import struct
import zipfile

from said.core.pack_catalog import safe_relative_path
from said.core.render_mark import archive_comment, read_archive
from . import valve_vpk
from .mod import STAMP
from .mod_port import MAX_BYTES, _check_name, _hash, _json
from .port_audio import _wav

RED_TYPES = {"ui", "room", "city", "street", "radio", "low_occlusion", "occlusion", "2d"}


def _zip(members, settings=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,"w") as archive:
        for name, blob in members.items():
            archive.writestr(zipfile.ZipInfo(name,STAMP),blob)
        if settings:
            archive.comment = archive_comment(settings, {k:_hash(v) for k,v in members.items()})
    with zipfile.ZipFile(buf) as archive:
        if archive.namelist()!=list(members) or any(archive.read(k)!=v for k,v in members.items()):
            raise ValueError("verify")
        if settings and read_archive(archive)["settings"]["review_sha256"]!=settings["review_sha256"]:
            raise ValueError("verify")
    return buf.getvalue()


def _riff(data):
    if (len(data)<44 or data[:4]!=b"RIFF" or data[8:12]!=b"WAVE"
            or int.from_bytes(data[4:8],"little")!=len(data)-8):
        raise ValueError("stage")
    offset, fmt, audio = 12, None, False
    for _ in range(128):
        if offset==len(data):
            if fmt and audio:
                return fmt
            break
        tag,n = struct.unpack_from("<4sI",data,offset)
        offset += 8
        if tag==b"fmt ":
            if fmt or n<16:
                break
            fmt=struct.unpack_from("<HHI",data,offset)
        if tag==b"data":
            if audio or not n:
                break
            audio=True
        offset += n+n%2
    raise ValueError("stage")


def _stage(base, target, take):
    # Only replace an existing, headerless native sound with a known numeric address.
    try:
        with zipfile.ZipFile(io.BytesIO(base)) as z:
            names=z.namelist()
            if (len(names)>4096 or names.count("info.json")!=1 or z.getinfo("info.json").file_size>65536
                    or len({n.lower() for n in names})!=len(names)):
                raise ValueError("stage")
            info=json.loads(z.read("info.json"))
            if not isinstance(info,dict) or info.get("format_version")!=2 or info.get("game") not in ("MSMR","MM","RCRA","MSM2"):
                raise ValueError("stage")
            ids=[name for name in names if re.fullmatch(r"(?:0|[1-9]\d{0,2})/[a-fA-F0-9]{16}",name)
                 and int(name.split("/")[0])<=255]
            if not target and len(ids)==1:
                target=ids[0]
            if target not in ids or not 44<=z.getinfo(target).file_size<=MAX_BYTES:
                raise ValueError("stage")
            original=z.read(target)
            if _riff(original)!=_riff(take) or take==original:
                raise ValueError("stage")
    except (RuntimeError,zipfile.BadZipFile,ValueError,RecursionError,struct.error,NotImplementedError) as exc:
        raise ValueError("stage") from exc
    meta={"game":info["game"],"name":"SAID Audio","author":"Local","format_version":2}
    return target,{"SAID.stage":_zip({"info.json":_json(meta),target:take})},meta["game"]


def package(files,kind,target,mode,*,review=None,confirmed=False):
    if (type(target) is not str or len(target)>180 or type(kind) is not str or type(mode) is not str
            or set(files)!=({"mod","base"} if kind=="stage" else {"mod"})
            or sum(len(raw) for _,raw in files.values())>MAX_BYTES):
        raise ValueError("files")
    name,take=files["mod"]
    _check_name(name)
    game=None
    if kind=="stage":
        if not name.lower().endswith((".wav",".wem")) or not files["base"][0].lower().endswith(".stage"):
            raise ValueError("stage")
        target,members,game=_stage(files["base"][1],target,take)
    else:
        if not name.lower().endswith(".wav"):
            raise ValueError("wav")
        fmt,span=_wav(take)
        if not any(take[span[0]:span[1]]):
            raise ValueError("silent")
        if kind=="redmod":
            if mode not in RED_TYPES or not re.fullmatch("[a-zA-Z0-9_]{1,140}",target):
                raise ValueError("event")
            prefix="mods/SAID_"+target+"/"
            settings={"name":"SAID_"+target,"version":"1.0.0","customSounds":[
                {"name":target,"type":"mod_sfx_"+mode,"file":"voice.wav","gain":1.0,"pitch":0.0}]}
            members={prefix+"info.json":_json(settings),prefix+"customSounds/voice.wav":take}
        elif kind in ("goldsrc","vpk"):
            if (not safe_relative_path(target) or not re.fullmatch(r"sound/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.wav",target)
                    or "music" in target.lower().split("/")):
                raise ValueError("sound_path")
            if fmt["rate"] not in (11025,22050,44100) or (kind=="goldsrc" and
                    (fmt["channels"]!=1 or fmt["rate"]>22050)):
                raise ValueError("source_wav")
            if kind=="goldsrc":
                members={"valve_addon/"+target:take}
            else:
                blob=valve_vpk.pack(target,take)
                _,member,part,offset,n,_,preload,crc=next(valve_vpk.directory(io.BytesIO(blob)))
                if member!=target or part!=valve_vpk.INLINE or preload or blob[offset:offset+n]!=take:
                    raise ValueError("verify")
                members={"custom/said_"+_hash(target.encode())[:10]+".vpk":blob}
        else:
            raise ValueError("unsupported")
    report={"schema":"said.pc.sound.v1","kind":kind,"target":target,"mode":mode if kind=="redmod" else "",
            "game":game,"inputs":{k:_hash(v) for k,(_,v) in files.items()},
            "outputs":{k:_hash(v) for k,v in members.items()}}
    pin=_hash(_json(report))
    if review is None and confirmed is False:
        return {**report,"review":pin}
    if confirmed is not True or review!=pin:
        raise ValueError("review")
    return _zip({**members,"report.json":_json(report)},{"workflow":"mod-port","review_sha256":pin,
                "format":kind,"changes":1})
