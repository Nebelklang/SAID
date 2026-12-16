"""Read-only inventory of Unity text and audio assets (needs the optional UnityPy adapter)."""
import hashlib
import re

from said.game import adapters

KINDS = {"TextAsset": "text", "AudioClip": "audio"}
SERIALIZED = re.compile(r"(?:.+\.assets|level.*|globalgamemanagers.*)", re.IGNORECASE)
SIDECAR = (".ress", ".resource")


def _asset_id(container, path_id):
    return hashlib.sha256((container + "\0" + str(path_id)).encode("utf-8")).hexdigest()


def claims(path, head):
    name = path.rsplit("/", 1)[-1]
    if name.lower().endswith(SIDECAR):
        return False
    return head.startswith(b"UnityFS\0") or bool(SERIALIZED.fullmatch(name))


def _record(container, obj, kinds, want):
    kind = KINDS.get(obj.type.name)
    if kind is None or kind not in kinds:
        return None, None
    asset_id = _asset_id(container, obj.path_id)
    if want is not None and asset_id != want:
        return None, None
    data = obj.read()
    row = {"id": asset_id, "adapter": "unity", "container": container, "path_id": obj.path_id, "kind": kind,
           "name": str(data.m_Name)}
    text = None
    if kind == "text":
        text = data.m_Script
        if isinstance(text, (bytes, bytearray)):
            text = bytes(text).decode("utf-8", errors="surrogateescape")
        row["chars"] = len(text)
    else:
        row.update(seconds=round(float(getattr(data, "m_Length", 0) or 0), 3),
                   channels=int(getattr(data, "m_Channels", 0) or 0),
                   frequency=int(getattr(data, "m_Frequency", 0) or 0))
    return row, text


def read_audio(base, record, max_bytes):
    raise ValueError("Audio export is not available for this adapter")


def scan(base, containers, kinds, want=None):
    unity = adapters.require("unity")
    records, texts, unreadable = [], {}, 0
    for container in containers:
        try:
            rows = []
            for obj in unity.load(str(base / container)).objects:
                row, text = _record(container, obj, kinds, want)
                if row:
                    rows.append(row)
                    if text is not None and want is not None:
                        texts[row["id"]] = text
        except Exception:
            unreadable += 1
            continue
        records.extend(rows)
        if want is not None and rows:
            break
    return records, texts, unreadable
