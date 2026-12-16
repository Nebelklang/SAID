"""Read a supplied PS2 DAT JSON table and patch fixed-size DAT members."""
import json
from unicodedata import normalize


_MAX_METADATA = 2 * 1024 * 1024
_MAX_FILES = 16384


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate DAT metadata field")
    return fields


def inspect_dat(data: bytes, metadata: bytes) -> list[dict]:
    """Indices follow Files order. Offset is already absolute, in bytes."""
    if type(data) is not bytes or type(metadata) is not bytes or len(metadata) > _MAX_METADATA:
        raise ValueError("Invalid DAT input or oversized metadata")
    try:
        table = json.loads(metadata.decode("utf-8-sig"), object_pairs_hook=_unique)
    except RecursionError as exc:
        raise ValueError("Nested DAT metadata") from exc
    if not isinstance(table, dict) or set(table) != {"Files"}:
        raise ValueError("Expected a PS2 DAT Files table")
    files = table["Files"]
    if not isinstance(files, list) or not 1 <= len(files) <= _MAX_FILES:
        raise ValueError("Invalid DAT member count")

    rows = []
    names = set()
    for index, entry in enumerate(files):
        if not isinstance(entry, dict) or set(entry) != {"Name", "Offset", "SizeBytes"}:
            raise ValueError("Invalid DAT member fields")
        name, start, size = entry["Name"], entry["Offset"], entry["SizeBytes"]
        if (not isinstance(name, str) or not 1 <= len(name) <= 255 or not name.isprintable()
                or name != name.strip() or name.endswith(".") or any(c in name for c in "/\\:")):
            raise ValueError("Invalid DAT display name")
        key = normalize("NFC", name).casefold()
        if key in names:
            raise ValueError("Ambiguous DAT member name")
        names.add(key)
        if (type(start) is not int or type(size) is not int or not 0 <= start <= 0x7FFFFFFF
                or not 1 <= size <= 0x7FFFFFFF or start + size > len(data)):
            raise ValueError("Invalid DAT member range")
        rows.append({"index": index, "offset": start, "size": size, "name": name})

    end = 0
    for row in sorted(rows, key=lambda item: item["offset"]):
        if row["offset"] < end:
            raise ValueError("Overlapping DAT members")
        end = row["offset"] + row["size"]
    return rows


def replace_dat(template: bytes, metadata: bytes, changes: dict[int, bytes]) -> bytes:
    """Replace only whole members, preserving gaps, padding and table order."""
    rows = inspect_dat(template, metadata)
    if type(changes) is not dict or len(changes) > len(rows):
        raise ValueError("Invalid DAT replacements")
    patches = []
    for index, value in changes.items():
        if type(index) is not int or not 0 <= index < len(rows):
            raise ValueError("Invalid DAT index")
        row = rows[index]
        if type(value) is not bytes or len(value) != row["size"]:
            raise ValueError("DAT replacement must match member length")
        patches.append((row["offset"], value))
    if not patches:
        return template
    result = bytearray(template)
    for start, value in patches:
        result[start:start + len(value)] = value
    return bytes(result)
