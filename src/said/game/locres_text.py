"""Unreal .locres bytes as plain `namespace.key<TAB>text` lines for the generic string-table reader; standard library only."""
from said.text.locres import LocresFile

MAX_LINES = 200_000


def as_text(data):
    """The table as lines; the key stands alone when the namespace is empty. Tabs and line breaks become spaces.

    Raises ValueError (LocresError) when the bytes are not a supported .locres layout."""
    document = LocresFile.from_bytes(bytes(data))
    rows = []
    for namespace, entry in document.entries():
        key = namespace + "." + entry.key if namespace else entry.key
        rows.append(" ".join(key.split()) + "\t" + " ".join(entry.value.replace("\t", " ").split()))
        if len(rows) >= MAX_LINES:
            break
    return "\n".join(rows)
