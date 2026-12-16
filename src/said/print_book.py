"""Portable EPUB drafts. Restore only editable data against a freshly indexed source."""
from said._display_copy import messages as _said_display_copy

import io
import json
import zipfile

from said import print_studio as studio
from said.print_studio import MIB, check, hash_bytes

SCHEMA = "said.print.book.v1"
# Three regular chunks leave one of the four v1 slots for a ZIP directory.
CHUNK = 11 * MIB


def _encode(data):
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def _layout(doc):
    return hash_bytes(_encode([doc["epub"], doc["supplement"], list(doc["artwork"])]))


def pack_book(doc, fetch, child=None):
    """Include the original, approved illustrations and separate editable page states."""
    check("epub" in doc and not doc["pages"])
    studio.validate(doc)
    raw = fetch(0)
    check(hash_bytes(raw) == doc["sha256"])
    # Earlier drafts predate chapter language fields. Rebuild only additive metadata
    # after proving that every old editable location still identifies the same content.
    if not any(key.startswith("lang-") for key in doc.get("supplement", {})):
        current, _ = studio.read_document("original.epub", raw)
        existing = doc.get("supplement", {})
        shared = {k: v for k, v in current["supplement"].items() if not k.startswith("lang-")}
        if shared == existing:
            doc = {**doc, "supplement": current["supplement"]}
    images = {}
    manifest = {
        "schema": SCHEMA,
        "sha256": doc["sha256"],
        "layout": _layout(doc),
        "svg_images": doc.get("svg_images", False),
        "direction": doc["direction"],
        "cursor": doc["cursor"],
        "resume": doc.get("resume", [0, 0]),
        "edits": doc["edits"],
        "pending": doc.get("pending", {}),
        "images": images,
        "chunks": 0,
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:

        def add(key, data, method=zipfile.ZIP_STORED):
            if out.tell() + len(data) > studio.MAX_INPUT:
                raise studio.BookMarkupError(
                    _said_display_copy['print_book.message_4'],
                    "Book project exceeds 32 MiB. Save the EPUB and image drafts separately.",
                )
            z.writestr(key, data, compress_type=method)

        def source(data, method):
            add(f"source-{manifest['chunks']}", data, method)
            manifest["chunks"] += 1

        separated = False
        for offset in range(0, len(raw), CHUNK):
            part = raw[offset : offset + CHUNK]
            method = studio.epub_text.member_method(part)
            # Store repetitive payloads verbatim. Keep the inner directory
            # compressed separately so the outer ZIP guard only counts its own entries.
            if not separated and method == zipfile.ZIP_STORED:
                cut = part.find(b"PK\x01\x02")
                if cut > 0:
                    source(part[:cut], method)
                    part = part[cut:]
                    method = studio.epub_text.member_method(part)
                    separated = True
            source(part, method)
        for number, path in enumerate(doc["artwork"], 1):
            parts = {}
            if path in doc.get("replacements", {}):
                data = fetch(number)
                check(hash_bytes(data) == doc["replacements"][path]["sha256"])
                add(f"approved-{number}", data)
                parts["approved"] = hash_bytes(data)
                if doc["replacements"][path].get("cover"):
                    parts["cover"] = True
                if "uses" in doc["replacements"][path]:
                    parts["uses"] = doc["replacements"][path]["uses"]
            if path in doc.get("children", {}):
                check(child is not None)
                page, get = child(path)
                check(page["sha256"] == doc["artwork"][path])
                meta, original, plate = studio.page_parts(page, get)
                check(hash_bytes(original) == doc["artwork"][path])
                add(f"page-{number}", meta)
                parts["page"] = hash_bytes(meta)
                if plate:
                    add(f"plate-{number}", plate)
            if parts:
                images[path] = parts
        meta = _encode(manifest)
        if len(meta) > 4 * MIB:
            raise studio.BookMarkupError(
                _said_display_copy['print_book.message_2'],
                "Book project exceeds 4 MiB of draft data.",
            )
        add("book.json", meta)
    result = out.getvalue()
    # Do not offer a project whose original or assets cannot be reopened.
    if len(result) > studio.MAX_INPUT:
        raise studio.BookMarkupError(
            _said_display_copy['print_book.message_1'],
            "Book project exceeds 32 MiB. Save the EPUB and image drafts separately.",
        )
    unpack_book("book.saidbook", result)
    return result


def unpack_book(name, raw):
    """No paths, workspace IDs, versions or derived source layouts are imported."""
    check(
        isinstance(name, str)
        and name.lower().endswith(".saidbook")
        and len(name) <= 180
        and "/" not in name
        and "\\" not in name
        and len(raw) <= studio.MAX_INPUT
    )
    files = studio.archive(raw)
    meta = files.pop("book.json")
    check(len(meta) <= 4 * MIB)
    manifest = json.loads(meta.decode("utf8"))
    count = manifest["chunks"]
    check(manifest["schema"] == SCHEMA and type(count) is int and 1 <= count <= 4)
    source = b"".join(files.pop(f"source-{i}") for i in range(count))
    check(hash_bytes(source) == manifest["sha256"])
    svg_images = manifest.get("svg_images", False)
    check(type(svg_images) is bool)
    doc, pages = studio.read_document("original.epub", source, svg_images=svg_images)
    check(isinstance(manifest["edits"], dict))
    if _layout(doc) != manifest["layout"]:
        # Older books predate XHTML document titles. Accept only the exact old
        # projection and never bind title edits to an unverified layout.
        previous = {
            k: v
            for k, v in doc["supplement"].items()
            if not k.startswith("document-title-")
        }
        if _layout({**doc, "supplement": previous}) != manifest["layout"] or any(
            key.startswith("document-title-") for key in manifest["edits"]
        ):
            raise studio.BookMarkupError(
                _said_display_copy['print_book.message_3'],
                "The text mapping in this book project does not match this SDK version.",
            )
    doc.update(
        name=name,
        direction=manifest["direction"],
        cursor=manifest["cursor"],
        edits=manifest["edits"],
    )
    studio.validate(doc)
    if doc["epub"]:
        studio.set_resume(doc, manifest["resume"])
    pending = manifest["pending"]
    check(
        isinstance(pending, dict)
        and all(
            k in doc["epub"]
            and isinstance(v, str)
            and 0 < len(v) <= 500000
            and "\0" not in v
            for k, v in pending.items()
        )
    )
    if pending:
        doc["pending"] = pending
    images = manifest["images"]
    check(isinstance(images, dict) and images.keys() <= doc["artwork"].keys())
    originals = studio.archive(source) if images else {}
    children = {}
    frozen = {}
    pixels = 0
    for number, path in enumerate(doc["artwork"], 1):
        if path not in images:
            continue
        parts = images[path]
        check(
            isinstance(parts, dict)
            and parts
            and parts.keys() <= {"page", "approved", "uses", "cover"}
            and (not ({"uses", "cover"} & parts.keys()) or "approved" in parts)
        )
        original = originals[path]
        with studio.picture(original) as im:
            pixels += im.width * im.height
            check(pixels <= 80000000)
            size = im.size
        if "page" in parts:
            page = files.pop(f"page-{number}")
            check(hash_bytes(page) == parts["page"])
            plate = files.pop(f"plate-{number}", None)
            children[path] = studio.read_page_parts(
                path.rsplit("/", 1)[-1][:160], page, original, plate
            )
        if "approved" in parts:
            data = files.pop(f"approved-{number}")
            check(hash_bytes(data) == parts["approved"])
            with studio.picture(data) as image:
                check(image.format == "PNG" and image.size == size)
                image.load()
            frozen[number] = data
            doc.setdefault("replacements", {})[path] = {
                "sha256": parts["approved"],
                "version": 0,
            }
            if "cover" in parts:
                check(parts["cover"] is True)
                doc["replacements"][path]["cover"] = True
            if "uses" in parts:
                doc["replacements"][path]["uses"] = parts["uses"]
    check(not files)
    if frozen:
        studio.export({**doc, "pending": {}}, {0: source, **frozen}.__getitem__)
    return doc, pages, frozen, children
