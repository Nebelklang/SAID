"""Read-only inventory of audio and text members in zip-style archives (pk3, pk4, zip, pak); standard library only."""
import hashlib
import re
import zipfile

ARCHIVES = (".pk3", ".pk4", ".zip", ".pak")
SIGNATURES = (b"\x03\x04", b"\x05\x06", b"\x07\x08")
AUDIO = {".wav", ".mp3", ".ogg", ".flac", ".aiff", ".aif", ".aifc", ".opus", ".m4a"}
TEXT = {".txt", ".str", ".sp", ".json", ".xml", ".csv", ".cfg", ".ini", ".tsv", ".srt", ".vtt", ".po", ".lang", ".loc",
        ".strings", ".properties"}
MAX_TEXT = 16 * 1024 * 1024
DRIVE = re.compile(r"^[A-Za-z]:")


def _asset_id(container, member):
    return hashlib.sha256((container + "\0" + member).encode("utf-8")).hexdigest()


def claims(path, head):
    return (path.lower().endswith(ARCHIVES) and head[:2] == b"PK" and head[2:4] in SIGNATURES)


def _safe(name):
    parts = name.replace("\\", "/").split("/")
    return not (name.startswith(("/", "\\")) or DRIVE.match(name) or ".." in parts or "\0" in name)


def _ext(name):
    base = name.rsplit("/", 1)[-1]
    return base[base.rfind("."):].lower() if "." in base else ""


def read_audio(base, record, max_bytes):
    """The member bytes and file name of one scanned audio record; refuses unsafe names and oversize members."""
    member = record["member"]
    if not _safe(member) or _ext(member) not in AUDIO:
        raise ValueError("Unsafe or non-audio member")
    try:
        with zipfile.ZipFile(base / record["container"]) as archive:
            info = archive.getinfo(member)
            if info.file_size != record.get("bytes") or format(info.CRC, "08x") != record.get("crc32"):
                raise ValueError("Audio archive member changed since the scan")
            if info.flag_bits & 1 or info.file_size > max_bytes:
                raise ValueError("Audio member is encrypted or too large")
            with archive.open(info) as stream:
                data = stream.read(max_bytes + 1)
    except (zipfile.BadZipFile, KeyError, OSError) as error:
        raise ValueError("Audio member is not readable") from error
    if len(data) > max_bytes:
        raise ValueError("Audio member is too large")
    return data, record["name"]


def scan(base, containers, kinds, want=None):
    records, texts, unreadable = [], {}, 0
    for container in containers:
        try:
            with zipfile.ZipFile(base / container) as archive:
                infos = archive.infolist()
                if any(info.flag_bits & 1 for info in infos):
                    raise ValueError("encrypted archive")
                rows = []
                for info in infos:
                    name = info.filename
                    if name.endswith("/"):
                        continue
                    ext = _ext(name)
                    kind = "audio" if ext in AUDIO else "text" if ext in TEXT else None
                    if kind is None or kind not in kinds:
                        continue
                    if not _safe(name):
                        unreadable += 1
                        continue
                    if kind == "text" and info.file_size > MAX_TEXT:
                        unreadable += 1
                        continue
                    asset_id = _asset_id(container, name)
                    if want is not None and asset_id != want:
                        continue
                    rows.append({"id": asset_id, "adapter": "zip", "container": container, "member": name,
                                 "kind": kind, "name": name.rsplit("/", 1)[-1], "bytes": info.file_size,
                                 "crc32": format(info.CRC, "08x")})
                    if kind == "text" and want is not None:
                        with archive.open(info) as stream:
                            data = stream.read(MAX_TEXT + 1)
                        if len(data) > MAX_TEXT:
                            raise ValueError("text member too large")
                        try:
                            texts[asset_id] = data.decode("utf-8-sig")
                        except UnicodeDecodeError:
                            # Older titles ship single-byte text; cp1252 keeps every byte readable.
                            texts[asset_id] = data.decode("cp1252", errors="replace")
        except Exception:
            unreadable += 1
            continue
        records.extend(rows)
        if want is not None and rows:
            break
    return records, texts, unreadable
