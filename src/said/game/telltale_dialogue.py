"""Read-only Western LanguageDatabase reader for the first Sam & Max episode.

Format references: TelltaleToolKit MetaStreamMagic and Languages/Langdb,
TTG Tools LangdbWorker. A numeric filename match is only a candidate.
An empty voice or animation handle must stay empty, even when IDs match.
"""
import struct
from pathlib import Path

from . import telltale_audio


_TYPES = (
    b"\x03\0\0\0\x16\0\0\0class LanguageDatabase\x69\xe9\x7f\xe7"
    b"\x16\0\0\0class LanguageResource\x6a\x5a\xa6\x35"
    b"\x0b\0\0\0class Flags\xf9\xb6\x9c\x7b"
)
_MBIN = {b"NIBM": 0, bytes.fromhex("64174afb"): 1, bytes.fromhex("914079eb"): 2}
_MAX_DB = 4 << 20
_PAIR = struct.Struct("<II")


def _check(valid):
    if not valid:
        raise ValueError("invalid_telltale_dialogue")


def probe(data: bytes) -> dict | None:
    """Require the complete class signatures and a consistent record table."""
    _check(isinstance(data, bytes))
    if data[:4] not in _MBIN:
        return None
    _check(len(data) <= _MAX_DB)
    body = (telltale_audio.mbin_payload(data) if _MBIN[data[:4]] else data)[4:]
    if not body.startswith(_TYPES):
        return None
    cursor = len(_TYPES)

    def pair():
        nonlocal cursor
        _check(cursor + 8 <= len(body))
        cursor += 8
        return _PAIR.unpack_from(body, cursor - 8)

    def field():
        nonlocal cursor
        span, size = pair()
        _check(span == size + 8 and size <= 65536 and cursor + size <= len(body))
        cursor += size
        try:
            value = body[cursor - size:cursor].decode("cp1252")
        except UnicodeDecodeError:
            raise ValueError("invalid_telltale_dialogue") from None
        _check(all(ord(c) >= 32 or c in "\t\r\n" for c in value))
        return value

    size, count = pair()
    _check(size == len(body) - len(_TYPES) and count <= min(65536, (size - 8) // 47))
    rows = []
    seen = set()
    for _ in range(count):
        key, resource = pair()
        _check(key == resource and key not in seen)
        seen.add(key)
        prefix, text, animation, voice = field(), field(), field(), field()
        _check(body[cursor:cursor+3] in (b"000", b"010", b"100", b"110")
               and body[cursor+3:cursor+7] == bytes(4))
        cursor += 7
        rows.append(dict(id=resource, text=text, prefix=prefix, voice=voice, animation=animation))
    _check(cursor == len(body))
    return dict(format="langdb", version=_MBIN[data[:4]], count=count, rows=rows)


def archive_dialogue(path: Path):
    """Yield only supported language members. Never expose archive directory paths."""
    members = [m for m in telltale_audio.archive_index(path)
               if m["name"].casefold().endswith(".langdb")]
    _check(len(members) <= 16 and sum(m["size"] for m in members) <= 16 << 20)
    for member in members:
        _check(0 < member["size"] <= _MAX_DB)
        result = probe(telltale_audio.read_entry(path, member))
        if result is not None:
            yield Path(member["name"]).name, result
