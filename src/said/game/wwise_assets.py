"""Read-only inventory of media embedded in Wwise sound banks (.bnk); standard library only.

Layout (little-endian): a bank is a run of sections, each a 4 byte tag, a uint32 length and the payload. BKHD comes
first; DIDX holds 12 byte entries (media id, offset, size) and DATA the media bytes the offsets point into.
A SoundbanksInfo.xml or .json file next to the banks names media ids; it is only a naming aid and never trusted."""
import json
import os
import struct
import xml.etree.ElementTree as ElementTree

from said.game.zip_assets import _asset_id

TAG = b"BKHD"
MAX_ENTRIES = 200000
MAX_SECTIONS = 4096
MAX_INFO = 64 * 1024 * 1024
INFO_NAMES = ("soundbanksinfo.xml", "soundbanksinfo.json")
SFX = "sfx"


def claims(path, head):
    return path.lower().endswith(".bnk") and head[:4] == TAG


def _sections(stream, size):
    """The (offset, length) of the first DIDX and DATA payloads; raises ValueError for an inconsistent bank."""
    found, pos, count = {}, 0, 0
    while pos < size:
        if pos + 8 > size or count >= MAX_SECTIONS:
            raise ValueError("bad section header")
        stream.seek(pos)
        head = stream.read(8)
        if len(head) < 8:
            raise ValueError("bad section header")
        tag, length = head[:4], struct.unpack("<I", head[4:])[0]
        if pos + 8 + length > size:
            raise ValueError("section runs past the file")
        if count == 0 and tag != TAG:
            raise ValueError("bank does not start with a header section")
        found.setdefault(tag, (pos + 8, length))
        pos += 8 + length
        count += 1
    return found


def _entries(stream, size, *, spans=False):
    found = _sections(stream, size)
    if b"DIDX" not in found:
        return []
    offset, length = found[b"DIDX"]
    if length % 12:
        raise ValueError("media index length is not a multiple of 12")
    if length // 12 > MAX_ENTRIES:
        raise ValueError("too many media entries")
    stream.seek(offset)
    data = stream.read(length)
    if len(data) != length:
        raise ValueError("media index is truncated")
    media = found.get(b"DATA", (0, 0))[1]
    rows = []
    for position in range(0, length, 12):
        media_id, start, count = struct.unpack_from("<III", data, position)
        if start + count > media:
            raise ValueError("media entry outside the data section")
        rows.append((media_id, found[b"DATA"][0] + start, count) if spans else (media_id, count))
    return rows


def _local(element):
    return element.tag.rsplit("}", 1)[-1]


def _number(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _file(element):
    """A normalized media row from one File element."""
    media_id = _number(element.get("Id"))
    short = next((child.text for child in element if _local(child) == "ShortName" and child.text), None)
    return None if media_id is None else {"id": media_id, "language": element.get("Language") or None,
                                          "short": short.strip() if short else None}


def _from_xml(data):
    root = ElementTree.fromstring(data)
    streamed = [_file(item) for group in root.iter() if _local(group) == "StreamedFiles"
                for item in group if _local(item) == "File"]
    banks = []
    for bank in root.iter():
        if _local(bank) != "SoundBank":
            continue
        text = {_local(child): (child.text or "").strip() for child in bank if len(child) == 0}
        files = [_file(item) for group in bank if _local(group) in ("IncludedMemoryFiles", "ReferencedStreamedFiles", "Media")
                 for item in group if _local(item) == "File"]
        banks.append({"path": text.get("Path", ""), "files": files})
    return streamed, banks


def _from_json(data):
    root = json.loads(data.decode("utf-8-sig"))
    root = root.get("SoundBanksInfo", root) if isinstance(root, dict) else {}

    def rows(items):
        return [{"id": _number(item.get("Id")), "language": item.get("Language") or None,
                 "short": item.get("ShortName") if isinstance(item.get("ShortName"), str) else None}
                for item in items if isinstance(item, dict)] if isinstance(items, list) else []
    banks = []
    for bank in root.get("SoundBanks", []) if isinstance(root.get("SoundBanks"), list) else []:
        if isinstance(bank, dict):
            files = [row for key in ("IncludedMemoryFiles", "ReferencedStreamedFiles", "Media")
                     for row in rows(bank.get(key))]
            banks.append({"path": bank.get("Path") if isinstance(bank.get("Path"), str) else "", "files": files})
    return rows(root.get("StreamedFiles")), banks


def _parse(path):
    """The naming index of one info file, or None when it is too large, unsafe or malformed."""
    try:
        if os.path.getsize(path) > MAX_INFO:
            return None
        with open(path, "rb") as stream:
            data = stream.read()
        if path.lower().endswith(".json"):
            streamed, banks = _from_json(data)
        elif b"<!ENTITY" in data.upper():
            return None
        else:
            streamed, banks = _from_xml(data)
    except (OSError, ValueError, ElementTree.ParseError):
        return None
    flat, per_bank = {}, {}
    for bank in banks:
        mine = per_bank.setdefault(bank["path"].replace("\\", "/").lower(), {})
        for row in bank["files"]:
            if row and row["id"] is not None:
                mine.setdefault(row["id"], row)
    for row in streamed + [row for bank in banks for row in bank["files"]]:
        if row and row["id"] is not None:
            flat.setdefault(row["id"], row)
    return {"flat": flat, "banks": per_bank}


def _info(base, folder, cache):
    """The parsed info file in one folder (parsed once per cache), or None."""
    if folder not in cache:
        cache[folder] = None
        try:
            with os.scandir(base / folder if folder else base) as handle:
                names = {item.name.lower(): item.name for item in handle if item.is_file(follow_symlinks=False)}
        except OSError:
            names = {}
        for wanted in INFO_NAMES:
            if wanted in names:
                cache[folder] = _parse(os.path.join(base / folder if folder else base, names[wanted]))
                if cache[folder] is not None:
                    break
    return cache[folder]


def _lookup(info, relative, media_id):
    """The info row for a media id; rows of the bank with the same path are preferred."""
    banks = info["banks"]
    mine = banks.get(relative.lower())
    if mine is None:
        same = [rows for key, rows in banks.items() if key.rsplit("/", 1)[-1] == relative.rsplit("/", 1)[-1].lower()]
        mine = same[0] if len(same) == 1 else {}
    return mine.get(media_id) or info["flat"].get(media_id)


def _readable(row):
    """The member name from an info row: <Language>/<ShortName path>.wem, or None when it names no file."""
    parts = [part.replace(":", "_") for part in (row["short"] or "").replace("\\", "/").split("/") if part not in ("", ".", "..")]
    if not parts:
        return None
    parts[-1] = (parts[-1][:parts[-1].rfind(".")] if "." in parts[-1] else parts[-1]) + ".wem"
    if row["language"]:
        parts.insert(0, row["language"].replace("/", "_").replace("\\", "_"))
    return "/".join(parts)


def _bank_rows(base, container, cache, want):
    path = base / container
    folder, _, file_name = container.rpartition("/")
    with open(path, "rb") as stream:
        entries = _entries(stream, os.path.getsize(path))
    info = _info(base, folder, cache) if entries else None
    stem = file_name.rsplit(".", 1)[0]
    rows, seen = [], set()
    for media_id, count in entries:
        known = _lookup(info, file_name, media_id) if info else None
        member = _readable(known) if known else None
        if member is None or member in seen:
            member = stem + "/" + str(media_id) + ".wem"
        if member in seen:
            continue
        seen.add(member)
        asset_id = _asset_id(container, member)
        if want is not None and asset_id != want:
            continue
        row = {"id": asset_id, "adapter": "wwise", "container": container, "member": member, "kind": "audio",
               "name": member.rsplit("/", 1)[-1], "bytes": count, "playable": False, "media_id": media_id}
        if known and known["language"]:
            row["wwise_language"] = known["language"]
        rows.append(row)
    return rows


def read_audio(base, record, max_bytes):
    """Wwise audio is not decoded here, so every record is refused."""
    raise ValueError("Audio export is not available for this adapter")


def scan(base, containers, kinds, want=None):
    records, cache, unreadable = [], {}, 0
    if "audio" not in kinds:
        return records, {}, 0
    for container in containers:
        try:
            rows = _bank_rows(base, container, cache, want)
        except (OSError, ValueError, struct.error):
            unreadable += 1
            continue
        records.extend(rows)
        if want is not None and rows:
            break
    return records, {}, unreadable


def name_streamed(base, records):
    """Give loose <media id>.wem records the readable member and language an info file knows; paths stay real."""
    cache = {}
    for row in records:
        path = row.get("path") or ""
        stem, dot, ext = path.rsplit("/", 1)[-1].rpartition(".")
        if row.get("kind") != "audio" or ext.lower() != "wem" or not stem.isdigit():
            continue
        folder = path.rpartition("/")[0]
        for place in (folder, folder.rpartition("/")[0]) if folder else ("",):
            info = _info(base, place, cache)
            known = info["flat"].get(int(stem)) if info else None
            if known:
                member = _readable(known)
                if member:
                    row["member"] = member
                row["media_id"] = int(stem)
                if known["language"]:
                    row["wwise_language"] = known["language"]
                break
