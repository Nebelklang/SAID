"""Read Telltale resources through the game's standard asset inventory."""
import json
from pathlib import Path

from . import telltale_audio, telltale_dialogue
from .loose_assets import _regular, _safe
from .zip_assets import _asset_id
from ..review.files import read_stable_bytes

AUDIO = {".vox", ".aud", ".wav", ".ogg", ".mp3", ".flac"}
TEXT = {".langdb"}
ARCHIVES = {".ttarch", ".ttarch2"}


def claims(path, head):
    ext=Path(path).suffix.casefold()
    return (_safe(path) and (ext in ARCHIVES or
            (ext in (".vox",".aud") and head.startswith(b"NIBM")) or
            (ext in TEXT and head[:4] in (b"NIBM",bytes.fromhex("64174afb"),bytes.fromhex("914079eb")))))


def _records(base, container):
    path,size=_regular(base,container)
    if path.suffix.casefold() in ARCHIVES:
        records=telltale_audio.archive_index(path)
    else:
        records=[dict(name=container,size=size)]
    for member in records:
        name=member["name"]
        ext=Path(name).suffix.casefold()
        kind="audio" if ext in AUDIO else "text" if ext in TEXT else None
        if not kind or not _safe(name) or not 0<member["size"]<=telltale_audio.MAX_BYTES:
            continue
        row=dict(id=_asset_id(container,name),adapter="telltale",container=container,member=name,
                 kind=kind,name=Path(name).name,bytes=member["size"],source_format=ext[1:])
        if "offset" in member:
            row["member_offset"]=member["offset"]
        if ext==".vox":
            if "offset" not in member:
                with path.open("rb") as stream:
                    if not telltale_audio.is_voice_header(stream.read(64)):
                        continue
            stem=Path(name).stem
            if len(stem)==8 and stem.isascii() and stem.isdecimal():
                row["resource_id"]=int(stem)
        yield row


def _read(base,record,limit):
    container,member=record["container"],record["member"]
    if (not _safe(container) or not _safe(member)
            or record["id"]!=_asset_id(container,member)
            or type(record["bytes"]) is not int or not 0<record["bytes"]<=limit):
        raise ValueError("Invalid Telltale asset")
    path,size=_regular(base,container)
    if path.suffix.casefold() in ARCHIVES:
        data=telltale_audio.read_entry(path,dict(name=member,offset=record.get("member_offset"),size=record["bytes"]))
    elif member==container and size==record["bytes"]:
        data=read_stable_bytes(path,limit=limit)
    else:
        raise ValueError("Telltale asset changed")
    if len(data)!=record["bytes"]:
        raise ValueError("Telltale asset changed")
    return data


def read_audio(base,record,max_bytes):
    ext=Path(record["name"]).suffix.casefold()
    if ext not in AUDIO:
        raise ValueError("Unsupported Telltale audio")
    try:
        data=_read(base,record,min(max_bytes,telltale_audio.MAX_BYTES))
        if ext in (".vox",".aud"):
            data=telltale_audio.decode(data)
            if len(data)>max_bytes:
                raise ValueError("Decoded audio exceeds the limit")
            return data,Path(record["name"]).with_suffix(".wav").name
    except (OSError,RuntimeError,ImportError) as error:
        raise ValueError("Telltale audio decoder is unavailable") from error
    return data,record["name"]


def read_text(base,record):
    try:
        document=telltale_dialogue.probe(_read(base,record,4<<20))
    except (OSError,RuntimeError,ImportError) as error:
        raise ValueError("Telltale dialogue is unavailable") from error
    if not document:
        raise ValueError("Unsupported Telltale dialogue")
    return json.dumps({str(row["id"]):row["text"] for row in document["rows"] if row["text"]},ensure_ascii=False)


def scan(base,containers,kinds,want=None):
    records,texts,unreadable=[],{},0
    for container in containers:
        try:
            rows=[row for row in _records(base,container)
                  if row["kind"] in kinds and (want is None or row["id"]==want)]
            if want is not None:
                for row in rows:
                    if row["kind"]=="text":
                        texts[want]=read_text(base,row)
            records.extend(rows)
            if want is not None and rows:
                break
        except (ValueError,OSError,RuntimeError,ImportError):
            unreadable+=1
    return records,texts,unreadable
