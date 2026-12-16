"""Portable comic drafts built from the same flat assets as an editable page."""
from said._display_copy import messages as _said_display_copy

import io
import json
import zipfile

from said import print_studio as studio
from said.print_studio import MIB, check, hash_bytes

SCHEMA = "said.print.comic.v1"
LIMIT_MESSAGE = (
    _said_display_copy['print_comic.message_1'],
    "This comic project exceeds 32 MiB. Save individual page projects.",
)


def _metadata_limit(size):
    if size > 4 * MIB:
        raise studio.BookMarkupError(
            _said_display_copy['print_comic.message_2'],
            "Comic draft data exceeds 4 MiB. Save individual page projects.",
        )


def pack_comic(doc, fetch):
    """Snapshot every page in reading order, with no machine-specific names."""
    studio.validate(doc)
    count = len(doc["pages"])
    check(1 < count <= studio.MAX_PAGES)
    out = io.BytesIO()
    hashes = []
    metadata = 0
    with zipfile.ZipFile(out, "w") as z:

        def add(key, data):
            if out.tell() + len(data) > studio.MAX_INPUT:
                raise studio.BookMarkupError(*LIMIT_MESSAGE)
            z.writestr(key, data)

        for i in range(count):
            meta, original, plate = studio._page_parts(doc, fetch, i)
            metadata += len(meta)
            _metadata_limit(metadata)
            hashes.append(hash_bytes(meta))
            add(f"page-{i}", meta)
            add(f"original-{i}", original)
            if plate:
                add(f"plate-{i}", plate)
        add(
            "comic.json",
            json.dumps(
                {"schema": SCHEMA, "cursor": doc["cursor"], "pages": hashes}
            ).encode(),
        )
    if out.tell() > studio.MAX_INPUT:
        raise studio.BookMarkupError(*LIMIT_MESSAGE)
    return out.getvalue()


def unpack_comic(name, raw):
    """Validate all originals, masks and plates before creating a new draft."""
    studio.check_project_input(name, raw)
    files = studio.archive(raw)
    check("comic.json" in files and len(files["comic.json"]) <= 16384)
    manifest = json.loads(files.pop("comic.json").decode())
    check(
        isinstance(manifest, dict)
        and set(manifest) == {"schema", "pages", "cursor"}
        and manifest["schema"] == SCHEMA
    )
    hashes = manifest["pages"]
    check(isinstance(hashes, list) and 1 < len(hashes) <= studio.MAX_PAGES)
    pages = []
    plates = {}
    doc = {
        "name": name,
        "pages": [],
        "lines": [],
        "sha256": hash_bytes(raw),
        "cursor": manifest["cursor"],
        "edits": {},
    }
    pixels = 0
    regions = 0
    metadata = 0
    for i, digest in enumerate(hashes):
        meta = files.pop(f"page-{i}", None)
        original = files.pop(f"original-{i}", None)
        plate = files.pop(f"plate-{i}", None)
        check(
            meta
            and len(meta) <= MIB
            and digest == hash_bytes(meta)
            and original
            and plate != b""
        )
        metadata += len(meta)
        _metadata_limit(metadata)
        with studio.picture(original) as image:
            pixels += image.width * image.height
            check(pixels <= studio.MAX_PAGE_PIXELS, _said_display_copy['print_comic.message_3'])
        page, _, _ = studio.read_page_parts(name, meta, original, plate)
        for key in ("direction", "credit"):
            check(doc.setdefault(key, page[key]) == page[key])
        rows = page["edits"]["0"]
        regions += len(rows)
        check(regions <= studio.MAX_REGIONS)
        if rows:
            doc["edits"][str(i)] = rows
        if plate:
            plates[-1 - i] = plate
            doc.setdefault("plates", {})[str(i)] = page["plates"]["0"]
        suffix = "png" if original.startswith(b"\x89PNG") else "jpg"
        label = f"{i + 1:04d}.{suffix}"
        doc["pages"].append(label)
        pages.append((label, original))
    check(not files)
    doc["page_sha256"] = [hash_bytes(data) for _, data in pages]
    studio.validate(doc)
    return doc, pages, plates
