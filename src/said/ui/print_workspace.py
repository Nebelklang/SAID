"""One local print library per writable browser-project store."""
from said._display_copy import messages as _said_display_copy

import json
import os
import sqlite3
import threading
import uuid
from base64 import b64decode, b64encode
from contextlib import closing
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
from zlib import error as CompressionError

from said import print_studio as studio

from .workspaces import local_path

_gate = threading.Lock()


class RegionOutsidePage(studio.epub_text.EditorError):
    """Only numeric geometry from a validated edit may reach the browser."""


class OCRUnavailable(Exception):
    pass


def _reader():
    import os

    from said.core.model_setup import configured_texture_model
    from said.game.texture_ocr import Reader

    root = os.environ.get("SAID_TEXTURE_MODELS") or configured_texture_model("pp-ocrv6")
    if not root:
        raise OCRUnavailable
    try:
        return Reader(root, threads=1)
    except (ValueError, OSError, ImportError, RuntimeError) as exc:
        raise OCRUnavailable from exc


class TranslationUnavailable(Exception):
    def __init__(self, reason="translation_unavailable", filename=None):
        super().__init__(reason)
        self.reason = reason
        self.details = {"reason":reason}
        if filename:
            self.details["file"] = filename
        if os.environ.get("SAID_PRINT_NLLB"):
            self.details["override"] = True


def _translation_path():
    from said.core.model_setup import _local_path, configured_texture_model
    from said.text.print_translation import MODEL_KEY, WEIGHTS
    from pathlib import Path
    from importlib.util import find_spec

    try:
        path = _local_path(os.environ.get("SAID_PRINT_NLLB") or None) or configured_texture_model(MODEL_KEY)
        if not path or not all(find_spec(name) for name in ("ctranslate2", "tokenizers")):
            return None
        if any((Path(path)/name).stat().st_size != size for name,(size,_) in WEIGHTS.items()):
            return None
        return path
    except (OSError, ValueError):
        return None


def _local_translation(projects, data, compute):
    """Shared by the print and dialogue editors while holding the model gate."""
    from ..core.model_setup import _local_path
    from ..text.print_translation import CpuTranslator, ModelFileError, WEIGHTS
    from ..core.model_readiness import PinnedDownload
    from pathlib import Path

    if data.get("noncommercial") is not True:
        raise TranslationUnavailable
    path = _translation_path()
    if not path:
        projects._print_translator = (None, None)
        raise TranslationUnavailable("translation_setup")
    def signature():
        return path, tuple(PinnedDownload.stamp(Path(path)/name) for name in WEIGHTS)
    try:
        path = _local_path(str(path))
        key, model = getattr(projects, "_print_translator", (None, None))
        current = signature()
        if key != current:
            projects._print_translator = (None, None)
            model = None
            model = CpuTranslator(path)
            if current != signature():
                raise TranslationUnavailable("translation_changed")
            projects._print_translator = (current, model)
    except ModelFileError as exc:
        raise TranslationUnavailable("translation_file", str(exc)) from exc
    except (ValueError, RuntimeError, ImportError, OSError) as exc:
        projects._print_translator = (None, None)
        raise TranslationUnavailable("translation_setup") from exc
    try:
        return compute(model)
    except (ValueError, RuntimeError, ImportError, OSError) as exc:
        raise TranslationUnavailable from exc


def _translation(projects, doc, data):
    from said.text.print_translation import (
        REVISION,
        backtranslate,
        review_batch,
        suggest,
        suggest_title,
    )

    batch = data["action"] == "batch"

    def compute(model):
        if data["action"] == "translate_title":
            return suggest_title(
                doc, model, index=data["index"], protect=data.get("protect")
            )
        if data["action"] == "backtranslate":
            return backtranslate(
                doc,
                model,
                data["language"],
                target=data.get("target"),
                index=data.get("index"),
                cursor=data.get("cursor"),
            )
        if batch:
            return review_batch(doc, model, data["language"], start=data.get("start"))
        return suggest(doc, model, data["language"], index=data.get("index"))

    local = compute(None)
    if data["action"] == "suggest" or (
        all(item["choices"] for item in local["proposals"])
        if batch
        else local["choices"]
    ):
        return local
    result = _local_translation(projects, data, compute)
    if batch or result["engine"] == "translation":
        result["revision"] = REVISION
    return result


class Conflict(Exception):
    pass


_CONTENT = ("edits", "direction", "bible", "pending")
_STATE = (*_CONTENT, "cursor", "resume")


def _ensure_history(db):
    db.execute("CREATE TABLE IF NOT EXISTS print_history(id TEXT,slot INTEGER,version INTEGER,cursor INTEGER,plates TEXT,state TEXT,PRIMARY KEY(id,slot))")


def _checkpoint(db, previous, doc):
    if all(previous.get(k) == doc.get(k) for k in _CONTENT):
        return
    key = doc["id"]
    slots = dict(
        db.execute("SELECT slot,version FROM print_history WHERE id=?", (key,))
    )
    slot = (
        min(slots, key=slots.get)
        if len(slots) >= 12
        else next(i for i in range(12) if i not in slots)
    )
    state = {k: previous[k] for k in _STATE if k in previous}
    db.execute(
        "INSERT OR REPLACE INTO print_history VALUES(?,?,?,?,?,?)",
        (
            key,
            slot,
            previous["version"],
            previous["cursor"],
            json.dumps(previous.get("plates", {}), sort_keys=True),
            json.dumps(state, ensure_ascii=False),
        ),
    )


def action(projects, data, *, binary=False, raw_input=None):
    if not projects or projects.read_only:
        raise PermissionError
    home = projects.root.parent
    locations = getattr(projects,"locations",None)
    op = data["action"]
    root = home
    if op in ("backup_catalog","backup_recover"):
        from .project_snapshots import print_catalog
        def library(key):
            if key=="home":
                return home
            if not locations or locations.failed or key not in locations.roots:
                raise ValueError("Unavailable library")
            return locations.checked(key)
        source = library(data["library"])
        if op=="backup_catalog":
            return print_catalog(source,data.get("offset",0))
        return _action(projects,data,library(data["destination"]),backup_root=source)
    if locations and op=="import":
        key = data.get("location") or locations.default
        if key not in locations.roots or locations.failed:
            raise ValueError("Unavailable library")
        if key!="home":
            root = locations.checked(key)
    elif locations and (op=="list" or "id" in data):
        roots = [home]
        for key in tuple(locations.roots):
            if key=="home" or key in locations.offline:
                continue
            try:
                current = locations.checked(key)
                if local_path(current,"print.sqlite3").is_file():
                    roots.append(current)
            except (OSError,ValueError):
                continue
        if op=="list":
            result = None
            unavailable = 0
            for current in roots:
                try:
                    shelf = _action(projects,data,current)
                except sqlite3.DatabaseError as exc:
                    if getattr(exc,"sqlite_errorcode",0) & 255 not in (sqlite3.SQLITE_NOTADB,sqlite3.SQLITE_CORRUPT):
                        raise
                    unavailable += 1
                    continue
                if result is None:
                    result = shelf
                else:
                    result["items"].extend(shelf["items"])
            if result is None:
                raise ValueError("Unreadable print library")
            if unavailable:
                result["unavailable"] = unavailable
            return result
        if len(roots)>1:
            found = []
            for current in roots:
                path = local_path(current,"print.sqlite3")
                if not path.is_file():
                    continue
                try:
                    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
                        db.execute("PRAGMA trusted_schema=OFF")
                        if db.execute("SELECT 1 FROM drafts WHERE id=?",(data["id"],)).fetchone():
                            found.append(current)
                except sqlite3.DatabaseError as exc:
                    if getattr(exc,"sqlite_errorcode",0) & 255 not in (sqlite3.SQLITE_NOTADB,sqlite3.SQLITE_CORRUPT):
                        raise
            if len(found)!=1:
                raise ValueError("Unavailable or ambiguous draft")
            root = found[0]
    return _action(projects,data,root,binary=binary,raw_input=raw_input)


def _action(projects, data, root, *, binary=False, raw_input=None, backup_root=None):
    def asset(raw, extension=None, report=None):
        if binary:
            return raw, extension, report
        if report:
            return {"bytes": b64encode(raw).decode(), "report": report}
        return {
            "bytes": b64encode(raw).decode(),
            **({"extension": extension} if extension else {}),
        }

    if not projects or projects.read_only:
        raise PermissionError
    path = local_path(root, "print.sqlite3")
    for candidate in (
        path,
        *(local_path(root, path.name + s) for s in ("-journal", "-wal", "-shm")),
    ):
        if candidate.exists() and (
            not candidate.is_file() or candidate.stat().st_nlink != 1
        ):
            raise ValueError("Invalid database path")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute(
            "CREATE TABLE IF NOT EXISTS drafts(id TEXT PRIMARY KEY, title TEXT, version INTEGER, body TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS pages(id TEXT, number INTEGER, data BLOB, PRIMARY KEY(id,number))"
        )
        op = data["action"]
        if op in ("list", "import", "backup_copy", "backup_recover"):
            db.execute("CREATE TABLE IF NOT EXISTS shelf_media(id TEXT PRIMARY KEY, medium TEXT NOT NULL)")
        if op == "backup_recover" and backup_root is not None:
            from .project_snapshots import restore_print
            db.execute("BEGIN IMMEDIATE")
            _ensure_history(db)
            return restore_print(db,backup_root,data["key"],data["pin"])
        if op == "unload":
            projects._print_translator = (None, None)
            return {"status": "released"}
        if op == "list":
            return {
                "local_mt": bool(_translation_path()),
                "fonts": studio.print_fonts.installed(),
                "font_options": studio.print_fonts.options(),
                "font_revision": studio.print_fonts.REVISION,
                "items": [
                    {"id": i, "name": t, "version": v, "medium": medium}
                    for i, t, v, medium in db.execute(
                        """SELECT d.id,d.title,d.version,coalesce(m.medium,
                           CASE WHEN lower(d.title) LIKE '%.txt' THEN 'book'
                                WHEN json_type(d.body,'$.epub')='object' AND json_extract(d.body,'$.epub')='{}' THEN 'picturebook'
                                WHEN json_extract(d.body,'$.epub') IS NOT NULL THEN 'book'
                                WHEN json_extract(d.body,'$.direction')='rtl' THEN 'manga'
                                ELSE 'comic' END)
                           FROM drafts d LEFT JOIN shelf_media m ON d.id=m.id
                           WHERE json_extract(d.body,'$.parent') IS NULL ORDER BY d.rowid DESC"""
                    )
                ],
            }

        def insert(doc, pages, plate=None):
            doc.update(id=uuid.uuid4().hex, version=1)
            medium = data.get("medium")
            if not doc.get("parent") and medium in ("book", "picturebook", "comic", "manga"):
                db.execute("INSERT INTO shelf_media VALUES(?,?)", (doc["id"], medium))
            doc.setdefault("bible", "")
            db.execute(
                "INSERT INTO drafts VALUES(?,?,1,?)",
                (doc["id"], doc["name"], json.dumps(doc)),
            )
            db.executemany(
                "INSERT INTO pages VALUES(?,?,?)",
                ((doc["id"], i, b) for i, (_, b) in enumerate(pages)),
            )
            if plate:
                db.execute("INSERT INTO pages VALUES(?,?,?)", (doc["id"], -1, plate))
            return doc

        if op == "import":
            raw = (
                raw_input
                if raw_input is not None
                else b64decode(data["bytes"], validate=True)
            )
            plate = None
            name = data["name"]
            if name.lower().endswith((".saidcomic", ".saidbook")):
                if name.lower().endswith(".saidcomic"):
                    from said.print_comic import unpack_comic

                    doc, pages, frozen = unpack_comic(name, raw)
                    children = {}
                else:
                    from said.print_book import unpack_book

                    doc, pages, frozen, children = unpack_book(name, raw)
                insert(doc, pages)
                db.executemany(
                    "INSERT INTO pages VALUES(?,?,?)",
                    ((doc["id"], i, b) for i, b in frozen.items()),
                )
                for path, (page, assets, plate) in children.items():
                    page.update(parent=doc["id"], resource=path)
                    insert(page, assets, plate)
                    doc.setdefault("children", {})[path] = page["id"]
                if children:
                    db.execute(
                        "UPDATE drafts SET body=? WHERE id=?",
                        (json.dumps(doc), doc["id"]),
                    )
                return doc
            if data["name"].lower().endswith(".saidprint"):
                doc, pages, plate = studio.unpack_page(data["name"], raw)
            else:
                doc, pages = studio.read_document(data["name"], raw)
            if data.get("medium") == "manga" and pages and name.lower().endswith((".cbz",".png",".jpg",".jpeg")):
                doc["direction"] = "rtl"
            return insert(doc, pages, plate)
        key = data["id"]
        if op in ("edition_apply", "backup_copy"):
            db.execute("BEGIN IMMEDIATE")
        if op in ("book_project", "comic_project"):
            db.execute("BEGIN")
        result = db.execute(
            "SELECT version,body FROM drafts WHERE id=?", (key,)
        ).fetchone()
        studio.check(result)
        version, body = result
        doc = json.loads(body)
        if (
            op in ("open", "save")
            and doc.get("epub")
            and "supplement" in doc
            and ("headings" not in doc or not doc.get("title_fields"))
        ):
            from said.epub_navigation import heading_index

            original = db.execute(
                "SELECT data FROM pages WHERE id=? AND number=0", (key,)
            ).fetchone()
            if original:
                try:
                    doc["headings"] = heading_index(doc, original[0])[0]
                except (ValueError, KeyError):
                    # Older text layouts remain accessible for manual recovery.
                    pass
        if op == "open":
            return doc
        if data["version"] != version:
            raise Conflict

        if op in ("backup_list", "backup_copy"):
            from .project_snapshots import print_history, restore_print
            studio.check(not doc.get("parent"))
            if op=="backup_list":
                return {"items":print_history(root,key)}
            _ensure_history(db)
            return restore_print(db,root,key,data["pin"])

        tracking = op in ("paragraph", "save", "confirm", "restore", "edition_apply")
        if tracking or op == "history":
            _ensure_history(db)
            if tracking:
                previous = {**doc, "edits": doc["edits"].copy()}
                if "pending" in doc:
                    previous["pending"] = doc["pending"].copy()
            if op in ("history", "restore"):
                plates = json.dumps(doc.get("plates", {}), sort_keys=True)
                if op == "history":
                    return {
                        "items": [
                            {"version": v, "cursor": c, "available": p == plates}
                            for v, c, p in db.execute(
                                "SELECT version,cursor,plates FROM print_history WHERE id=? ORDER BY version DESC",
                                (key,),
                            )
                        ]
                    }
                studio.check(
                    type(data.get("previous")) is int and 0 < data["previous"] < version
                )
                row = db.execute(
                    "SELECT state FROM print_history WHERE id=? AND version=? AND plates=?",
                    (key, data["previous"], plates),
                ).fetchone()
                if not row:
                    raise Conflict
                state = json.loads(row[0])
                for field in _STATE:
                    if field in state:
                        doc[field] = state[field]
                    else:
                        doc.pop(field, None)
                studio.validate(doc)

        def fetch(i):
            record = db.execute(
                "SELECT data FROM pages WHERE id=? AND number=?", (key, i)
            ).fetchone()
            studio.check(record is not None, _said_display_copy['ui.print_workspace.message_1'])
            return record[0]

        if op in ("edition_match", "edition_preview", "edition_apply"):
            from said.game.print_editions import merge_page, suggest_pairs

            donor_id, page = data["donor"], data["donorPage"]
            field = data["field"]
            studio.check(
                isinstance(donor_id, str) and donor_id != key and doc["pages"]
                and type(page) is int and type(data["donorVersion"]) is int
                and field in ("source", "target")
            )
            found = db.execute(
                "SELECT body FROM drafts WHERE id=? AND version=?",
                (donor_id, data["donorVersion"]),
            ).fetchone()
            if not found:
                raise Conflict
            other = json.loads(found[0])
            studio.check(0 <= page < len(other["pages"]))
            current = doc["cursor"]
            studio.check(type(data["page"]) is int and current == data["page"])
            color = doc["edits"].get(str(current), [])
            donor = other["edits"].get(str(page), [])
            original, plate = studio.page_assets(doc, fetch, current)
            if op == "edition_match":
                def fetch_other(i):
                    record = db.execute(
                        "SELECT data FROM pages WHERE id=? AND number=?", (donor_id, i)
                    ).fetchone()
                    studio.check(record is not None)
                    return record[0]

                raw = studio.original_page(other, fetch_other, page)
                with studio.picture(original) as first, studio.picture(raw) as second:
                    pairs = suggest_pairs(
                        color, donor, first.size, second.size, field, data.get("mirror", False)
                    )
                from said.game.print_editions import _eligible

                return {
                    "pairs": pairs,
                    "available": [i for i, row in enumerate(color) if _eligible(row)],
                    "texts": [row[field] for row in donor],
                }
            rows = merge_page(color, donor, field, data["pairs"], data["wrap"])
            doc["edits"][str(current)] = rows
            studio.validate(doc)
            report = {}
            rendered = studio.render(original, rows, plate=plate, report=report)
            binding = [
                key, version, current, donor_id, data["donorVersion"], page, field,
                data["pairs"], data["wrap"], report["sha256"],
            ]
            ticket = studio.hash_bytes(json.dumps(binding).encode())
            if op == "edition_preview":
                from said.game.print_analysis import _png

                with studio.picture(rendered) as proof:
                    proof.thumbnail((1400, 1800))
                    sample = b64encode(_png(proof)).decode("ascii")
                return {"proof": sample, "ticket": ticket, "outside": report["outside"]}
            if data.get("ticket") != ticket:
                raise Conflict

        if op == "repeat_groups":
            from said.text.print_translation import repeated_groups

            return repeated_groups(doc, start=data.get("start", 0))
        if op == "repetitions":
            from said.text.print_translation import repetitions

            return repetitions(doc, index=data.get("index"))
        if op == "chapter_view":
            from said.epub_reader import chapter_view

            studio.check("epub" in doc and type(data.get("original")) is bool)
            return chapter_view(
                doc, fetch, original=data["original"], position=data.get("position")
            )
        if op == "navigation_review":
            from said.epub_navigation import review

            studio.check(doc.get("epub") and str(doc["cursor"]) in doc["epub"])
            return review(doc, fetch, start=data.get("start"))
        if op == "spacing":
            studio.check(doc.get("epub"))
            return studio.epub_text.spacing_review(doc, data.get("start", 0))
        if op == "paragraph":
            studio.check(doc.get("epub") and str(doc["cursor"]) in doc["epub"])
            try:
                if "sentence" in data:
                    studio.check("draft" not in data and not data.get("apply"))
                    return studio.epub_text.align_phrase(
                        doc, data["sentence"], data.get("selection")
                    )
                review = studio.epub_text.paragraph(doc, data.get("draft"))
            except studio.epub_text.ParagraphError as exc:
                raise studio.BookMarkupError(str(exc), exc.english) from exc
            if data.get("apply") is not True:
                return review
            studio.check(review.get("changed"))
            position = str(doc["cursor"])
            if any(review["values"]):
                doc["edits"][position] = review["values"]
            else:
                doc["edits"].pop(position, None)
            studio.validate(doc)
        if op == "image_uses":
            return studio.image_uses(doc, fetch(0), data["path"])
        if op == "book_image":
            path = data["path"]
            studio.check(path in doc.get("artwork", {}))
            if path in doc.get("replacements", {}):
                raw = fetch(list(doc["artwork"]).index(path) + 1)
                studio.check(
                    studio.hash_bytes(raw) == doc["replacements"][path]["sha256"]
                )
            else:
                _, pages = studio.illustration(doc, fetch(0), path)
                raw = pages[0][1]
            return asset(raw)
        if op == "illustration":
            path = data["path"]
            studio.check(path in doc.get("artwork", {}))
            child_id = doc.get("children", {}).get(path)
            if child_id:
                child = json.loads(
                    db.execute(
                        "SELECT body FROM drafts WHERE id=?", (child_id,)
                    ).fetchone()[0]
                )
                return child
            child, pages = studio.illustration(doc, fetch(0), path)
            child.update(parent=key, resource=path, bible=doc["bible"])
            insert(child, pages)
            doc.setdefault("children", {})[path] = child["id"]
        elif op == "use_image":
            # Use only the server-side child bound to this exact book and resource.
            child = doc
            key = child["parent"]
            version = data["bookVersion"]
            found = db.execute(
                "SELECT body FROM drafts WHERE id=? AND version=?", (key, version)
            ).fetchone()
            if not found:
                raise Conflict
            doc = json.loads(found[0])
            path = child["resource"]
            studio.check(
                doc["children"][path] == child["id"]
                and child["sha256"] == doc["artwork"][path]
            )
            studio.check(any(r["target"] for r in child["edits"].get("0", [])))

            def image_data(i):
                return db.execute(
                    "SELECT data FROM pages WHERE id=? AND number=?", (child["id"], i)
                ).fetchone()[0]

            _, rendered = studio.export(child, image_data)
            studio.check(len(rendered) <= 12 * studio.MIB)
            db.execute(
                "INSERT OR REPLACE INTO pages VALUES(?,?,?)",
                (key, list(doc["artwork"]).index(path) + 1, rendered),
            )
            prior = doc.get("replacements", {}).get(path, {})
            doc.setdefault("replacements", {})[path] = {
                "sha256": studio.hash_bytes(rendered),
                "version": child["version"],
            }
            uses = data.get("uses", prior.get("uses"))
            cover = data.get("cover", prior.get("cover", False))
            studio.check(type(cover) is bool)
            if cover:
                doc["replacements"][path]["cover"] = True
            if uses is not None:
                doc["replacements"][path]["uses"] = uses
            # Reject an oversized or incompatible snapshot before committing either row.
            studio.export(doc, fetch)
        elif op == "original_image":
            doc["replacements"].pop(data["path"])
        if op == "book_project":
            from said.print_book import pack_book

            def page_state(path):
                page_id = doc["children"][path]
                page = json.loads(
                    db.execute(
                        "SELECT body FROM drafts WHERE id=?", (page_id,)
                    ).fetchone()[0]
                )
                studio.check(page["parent"] == key and page["resource"] == path)

                def get(i):
                    return db.execute(
                        "SELECT data FROM pages WHERE id=? AND number=?", (page_id, i)
                    ).fetchone()[0]

                return page, get

            return asset(pack_book(doc, fetch, page_state), "saidbook")
        if op == "comic_project":
            from said.print_comic import pack_comic

            return asset(pack_comic(doc, fetch), "saidcomic")
        if op == "project":
            return asset(studio.pack_page(doc, fetch), "saidprint")
        if op == "recover":
            studio.check(version == 1 and doc.get("epub"))
            old = db.execute(
                "SELECT body FROM drafts WHERE id=? AND version=?",
                (data["old"], data["oldVersion"]),
            ).fetchone()
            if not old:
                raise Conflict
            studio.recover_text(doc, json.loads(old[0]))
        elif op == "plate":
            page = doc["cursor"]
            studio.check(doc["pages"])
            reference = b64decode(data["bytes"], validate=True)
            studio.check_plate(studio.original_page(doc, fetch, page), reference)
            db.execute(
                "INSERT OR REPLACE INTO pages VALUES(?,?,?)",
                (key, -page - 1, reference),
            )
            doc.setdefault("plates", {})[str(page)] = studio.hash_bytes(reference)
        elif op == "save":
            doc.update({k: data[k] for k in ("edits", "cursor", "direction", "bible")})
            studio.check(isinstance(doc["bible"], str) and len(doc["bible"]) <= 20)
            studio.validate(doc)
            if doc.get("epub"):
                studio.set_resume(doc, data.get("resume", [0, 0]))
            for k, rows in doc["edits"].items():
                if doc["pages"] and rows:
                    with studio.picture(studio.original_page(doc, fetch, int(k))) as im:
                        for number, row in enumerate(rows, 1):
                            for axis, size, limit, label in (
                                ("x", "w", im.width, "Breite"),
                                ("y", "h", im.height, _said_display_copy['ui.print_workspace.message_19']),
                            ):
                                available = limit - row[axis]
                                if row[size] <= available:
                                    continue
                                hint = (
                                    f"{label}{_said_display_copy['ui.print_workspace.message_20']}{available}{_said_display_copy['ui.print_workspace.message_21']}{axis.upper()}{_said_display_copy['ui.print_workspace.message_22']}"
                                    if available >= 4
                                    else f"{axis.upper()} verkleinern. Die Seite misst "
                                    f"{im.width} × {im.height} px."
                                )
                                dimension = "width" if axis == "x" else "height"
                                advice = (
                                    f"Set the {dimension} to at most {available} px or reduce {axis.upper()}."
                                    if available >= 4
                                    else f"Reduce {axis.upper()}. The page is {im.width} × {im.height} px."
                                )
                                raise RegionOutsidePage(
                                    f"{_said_display_copy['ui.print_workspace.message_23']}{int(k) + 1}{_said_display_copy['ui.print_workspace.message_24']}{number}{_said_display_copy['ui.print_workspace.message_25']}{hint}",
                                    f"Page {int(k) + 1}, region {number} extends beyond the image. {advice}",
                                )
        if op == "confirm":
            k = str(doc["cursor"])
            studio.check(k in doc.get("pending", {}) and k in doc["edits"])
            doc["pending"].pop(k)
        if op in (
            "paragraph",
            "restore",
            "save",
            "plate",
            "edition_apply",
            "recover",
            "confirm",
            "illustration",
            "use_image",
            "original_image",
        ):
            doc["version"] += 1
            if (
                db.execute(
                    "UPDATE drafts SET version=?,body=? WHERE id=? AND version=?",
                    (version + 1, json.dumps(doc), key, version),
                ).rowcount
                != 1
            ):
                raise Conflict
            if tracking:
                _checkpoint(db, previous, doc)
            if op == "illustration":
                return child
            if op in (
                "restore",
                "paragraph",
                "edition_apply",
                "recover",
                "confirm",
                "use_image",
                "original_image",
            ):
                return doc
            return {"version": version + 1, "plates": doc.get("plates", {})}
        if op in ("suggest", "translate", "batch", "backtranslate", "translate_title"):
            return {**_translation(projects, doc, data), "document": doc["id"], "version": version}
        if op in ("ocr", "vertical", "bubbles", "line_readings"):
            from said.game.print_analysis import propose, vertical_reading

            studio.check(doc["pages"])
            i = doc["cursor"]
            if op == "bubbles":
                from said.game.print_bubbles import vertical_bubbles

                return {"suggestions": vertical_bubbles(studio.original_page(doc, fetch, i), _reader())}
            if op == "ocr":
                from said.game.print_bubbles import group_lines

                raw = studio.original_page(doc, fetch, i)
                reader = _reader()
                result = propose(raw, reader=reader)
                result["singles"] = []
                result["groups"] = group_lines(raw, result["suggestions"], singles=result["singles"])
                if data.get("auto") is True:
                    from said.game.print_bubbles import specialize
                    db.execute("CREATE TABLE IF NOT EXISTS shelf_media(id TEXT PRIMARY KEY, medium TEXT NOT NULL)")
                    selected = db.execute("SELECT medium FROM shelf_media WHERE id=?", (doc.get("parent") or key,)).fetchone()
                    specialize(raw, result, reader, selected[0] if selected else "auto", doc["direction"])
                return result
            studio.check(type(data["index"]) is int and data["index"] >= 0)
            row = doc["edits"][str(i)][data["index"]]
            if op == "line_readings":
                from said.game.print_analysis import line_readings
                from said.game.print_changes import line_effects

                choices = line_readings(studio.original_page(doc, fetch, i), row, _reader())
                return {
                    "choices": choices,
                    "effects": [line_effects(row, item) for item in choices],
                }
            return {"columns": vertical_reading(studio.original_page(doc, fetch, i), row, _reader())}
        if op == "repair_lines":
            from said.game.print_analysis import _proof_area

            index = data["index"]
            studio.check(doc["pages"] and type(index) is int and index >= 0)
            i = doc["cursor"]
            row = doc["edits"][str(i)][index].copy()
            studio.check(
                row.get("background", "solid")
                in ("solid", "marks", "strokes", "restore")
                and row["target"].strip()
            )
            row.pop("repair_lines", None)
            source, local, _ = _proof_area(studio.original_page(doc, fetch, i), row, None)
            lines = data["lines"]
            studio.check(isinstance(lines, list))
            report = None
            if data.get("suggest") is True:
                from said.game.print_analysis import frame_candidates

                studio.check(not lines)
                plain = studio.render(source, [local], layer="repair")
                with (
                    studio.picture(source) as original,
                    studio.picture(plain) as repaired,
                ):
                    lines = frame_candidates(original, repaired, local["paper"])
                report = {"lines": lines}
                if not lines:
                    return asset(plain, report=report)
            if lines:
                local["repair_lines"] = lines
            try:
                raw = studio.render(source, [local], layer="repair")
            except ValueError as exc:
                raise studio.BookMarkupError(
                    _said_display_copy['ui.print_workspace.message_5'],
                    "Choose two matching line pixels with contrast against the fill and check the repair mask."
                ) from exc
            return asset(raw, report=report)
        if op == "effect_partners":
            from said.game.print_analysis import effect_partners

            return {"pairs": effect_partners(doc, data["index"])}
        if op in ("compare_letters", "compare_words", "compare_inset"):
            from said.game.print_changes import compare_inset, compare_letters

            if op == "compare_inset":
                result = compare_inset(
                    doc, fetch, data["index"], data["custom"], data.get("protect")
                )
            else:
                result = compare_letters(
                    doc, fetch, data["index"], data["custom"],
                    words=op == "compare_words", protect=data.get("protect"),
                )
            return {**result, "id": doc["id"], "version": version, "cursor": doc["cursor"],
                    "index": data["index"], "target": data["custom"]}
        if op == "compare_effects":
            from said.game.print_analysis import compare_effects

            result = compare_effects(
                doc,
                fetch,
                data["index"],
                data.get("second"),
                match_font=data.get("match_font", False),
                custom=data.get("custom"),
                fit_spacing=data.get("fit_spacing", False),
                proof_font=data.get("proof_font"),
            )
            return {
                **result,
                "id": doc["id"],
                "version": doc["version"],
                "cursor": doc["cursor"],
                "first": data["index"],
                "second": data.get("second"),
            }
        if op == "compare_transfer":
            from said.game.print_analysis import compare_transfer

            return compare_transfer(doc, fetch, data["index"], data["reference"])
        if op == "sample_color":
            from said.game.print_analysis import sample_color

            i, index = doc["cursor"], data["index"]
            studio.check(doc["pages"] and type(index) is int and index >= 0)
            row = doc["edits"][str(i)][index]
            with studio.picture(studio.original_page(doc, fetch, i)) as page:
                return sample_color(page, row, data["point"])
        if op == "geometry":
            studio.check(doc["pages"])
            i = doc["cursor"]
            with studio.picture(studio.original_page(doc, fetch, i)) as im:
                rows = doc["edits"][str(i)]
                index, box = data["index"], data["box"]
                if data.get("inset") is True:
                    from said.game.print_analysis import inset_frame

                    studio.check(type(index) is int and 0 <= index < len(rows))
                    row = rows[index]
                    studio.check(
                        row.get("shape", "rect") == "rect"
                        and isinstance(box, dict)
                        and set(box) == {"x", "y", "w", "h"}
                    )
                    x, y, w, h = [box[key] for key in ("x", "y", "w", "h")]
                    studio.check(
                        all(type(n) is int for n in (x, y, w, h))
                        and min(x, y) >= 0
                        and min(w, h) >= 4
                        and w * h <= 1_000_000
                        and x + w <= im.width
                        and y + h <= im.height
                    )
                    suggestion = inset_frame(
                        im.crop((x, y, x + w, y + h)), row["paper"]
                    )
                    if suggestion:
                        suggestion["x"] += x
                        suggestion["y"] += y
                    return {"box": suggestion}
                conflict = studio.overlap_index(im.size, rows, index, box)
                return {
                    "conflict": conflict,
                    "strokes": studio.reanchor_strokes(im, rows[index], box)
                    if conflict is None
                    else None,
                }
        if op in ("strokes", "periods"):
            from io import BytesIO

            from PIL import Image

            from said.game.print_lettering import stroke_mask

            i = doc["cursor"]
            studio.check(
                doc["pages"] and type(data["index"]) is int and data["index"] >= 0
            )
            row = doc["edits"][str(i)][data["index"]]
            x, y, w, h = [row[k] for k in ("x", "y", "w", "h")]
            with studio.picture(studio.original_page(doc, fetch, i)) as page:
                studio.check(
                    x + w <= page.width and y + h <= page.height and w * h <= 1_000_000
                )
                if op == "periods":
                    from said.game.print_lettering import pattern_periods

                    return {"periods": pattern_periods(page, row)}
                patch = page.crop((x, y, x + w, y + h)).convert("RGBA")
            report = {}
            mask, points = stroke_mask(
                patch,
                row["paper"],
                data.get("points"),
                report=report,
                toggle=data.get("toggle"),
                interior=data.get("interior", False),
                stencil=studio._stencil(row),
            )
            overlay = Image.new("RGBA", patch.size, (255, 72, 16, 185))
            overlay.putalpha(mask.point(lambda a: a * 0.72))
            patch.alpha_composite(overlay)
            buf = BytesIO()
            patch.save(buf, "PNG")
            return asset(buf.getvalue(), report={**report, "points": points})
        if op in (
            "measure",
            "auto_fit",
            "measure_gradient",
            "measure_relief",
            "compare_color_shape",
            "compare_faces",
            "compare_lines",
            "compare_heights",
            "compare_outline",
            "compare_turns",
        ):
            from said.game.print_analysis import (
                compare_color_shape,
                compare_faces,
                compare_heights,
                compare_lines,
                compare_outline,
                compare_turns,
                measure,
                measure_gradient,
                measure_relief,
            )

            i = doc["cursor"]
            studio.check(
                doc["pages"] and type(data["index"]) is int and data["index"] >= 0
            )
            rows = doc["edits"][str(i)]
            raw, plate = studio.page_assets(doc, fetch, i)
            if op == "compare_turns":
                return compare_turns(
                    raw,
                    rows[data["index"]],
                    plate,
                    data.get("angles"),
                    tracking=data.get("tracking"),
                )
            if op == "auto_fit":
                from said.game.print_autofit import MAX_FIT_PIXELS, auto_fit

                index = data["index"]
                studio.check(index < len(rows))
                row = rows[index]
                if row["w"] * row["h"] > MAX_FIT_PIXELS:
                    raise studio.BookMarkupError(
                        f"{_said_display_copy['ui.print_workspace.message_6']}{MAX_FIT_PIXELS}{_said_display_copy['ui.print_workspace.message_7']}",
                        f"Region too large. Use Adjust region to reduce the area to at most {MAX_FIT_PIXELS} pixels.",
                    )
                try:
                    fit = auto_fit(raw, rows[index])
                except (ValueError, OSError) as exc:
                    raise studio.BookMarkupError(
                        _said_display_copy['ui.print_workspace.message_14'],
                        "Check the short Latin line or Japanese heading and translation. "
                        "Select a rectangle with a small margin on uniform paper.",
                    ) from exc
                return {**fit, "id": doc["id"], "version": version, "cursor": i, "index": index}
            if op == "compare_outline":
                try:
                    return compare_outline(
                        raw,
                        rows[data["index"]],
                        plate,
                        fit_spacing=data.get("fit_spacing", False),
                    )
                except ValueError as exc:
                    raise studio.BookMarkupError(
                        _said_display_copy['ui.print_workspace.message_15'],
                        "Choose light text with a dark outline. Check the mask, contrast and depth."
                    ) from exc
            if op in ("compare_color_shape", "measure_relief", "measure_gradient"):
                index = data["index"]
                try:
                    if op == "compare_color_shape":
                        fit = compare_color_shape(raw, rows[index], plate)
                    elif op == "measure_relief":
                        fit = measure_relief(raw, rows[index])
                    else:
                        split = data.get("split", False)
                        studio.check(type(split) is bool)
                        fit = measure_gradient(raw, rows[index], split=split)
                except ValueError as exc:
                    if op == "compare_color_shape":
                        raise studio.BookMarkupError(
                            _said_display_copy['ui.print_workspace.message_17'],
                            "No matching lettering. Check the short Latin source, translation and rectangular area with vivid letters.",
                        ) from exc
                    if op == "measure_relief":
                        raise studio.BookMarkupError(
                            _said_display_copy['ui.print_workspace.message_18'],
                            "No clear depth. Select the full colored text with a dark outline and gray sides on a light background.",
                        ) from exc
                    raise studio.BookMarkupError(
                        _said_display_copy['ui.print_workspace.message_16'],
                        "No reliable color reading. Select vivid lettering on a neutral background more closely.",
                    ) from exc
                return {**fit, "id": doc["id"], "version": version, "cursor": i, "index": index}
            analyze = {
                "measure": measure,
                "compare_faces": compare_faces,
                "compare_lines": compare_lines,
                "compare_heights": compare_heights,
            }[op]
            return analyze(raw, rows[data["index"]], plate)
        if op in ("page", "preview"):
            i = data["page"]
            studio.check(type(i) is int and 0 <= i < len(doc["pages"]))
            raw, plate = studio.page_assets(doc, fetch, i)
            if op == "preview":
                # Render a single draft against the requested saved revision.
                # This branch never writes a new version or changes other regions.
                if "trial" in data:
                    trial = data["trial"]
                    rows = doc["edits"].get(str(i), [])
                    studio.check(isinstance(trial,dict) and set(trial) in ({"index","target","drop"},{"index","target","drop","cover_ink"}))
                    index = trial["index"]
                    studio.check(type(index) is int and 0 <= index < len(rows))
                    studio.check(isinstance(trial["target"],str) and trial["target"].strip())
                    studio.check(isinstance(trial["drop"],list) and all(
                        field in ("turns","tracking","trace","inset") for field in trial["drop"]))
                    row = dict(rows[index],target=trial["target"])
                    if "cover_ink" in trial:
                        studio.check(type(trial["cover_ink"]) is bool)
                        if trial["cover_ink"]:
                            row["cover_ink"] = True
                        else:
                            row.pop("cover_ink",None)
                    for field in trial["drop"]:
                        if field in ("trace", "inset"):
                            studio.check(field in row)
                        if field == "inset":
                            row.update(outline="#000000", stroke=4)
                        row.pop(field,None)
                    rows[index] = row
                    studio.validate(doc)
                report = {}
                raw = studio.render(
                    raw,
                    doc["edits"].get(str(i), []),
                    plate=plate,
                    report=report,
                    layer=data.get("layer", "composite"),
                )
                return asset(raw, report=report)
            return asset(raw)
        studio.check(op in ("export", "svg", "txt", "psd"))
        report = (
            {} if binary and (op == "svg" or op == "export" and "epub" in doc) else None
        )
        ext, raw = studio.export(
            doc,
            fetch,
            svg=op == "svg",
            plain_text=op == "txt",
            psd=op == "psd",
            report=report,
        )
        return asset(raw, ext, report=report)


def import_file(handler, size):
    from urllib.parse import unquote

    if not size or size > studio.MAX_INPUT:
        handler.json({"error": _said_display_copy['ui.print_workspace.message_2'], "error_en": "File size outside the import limit."}, 413)
        return
    filename = handler.one_header("X-SAID-Filename")
    if not filename or len(filename) > 2200:
        handler.json({"error": _said_display_copy['ui.print_workspace.message_3'], "error_en": "File name missing or too long."}, 400)
        return
    medium = handler.one_header("X-SAID-Print-Medium")
    if medium not in (None, "book", "picturebook", "comic", "manga"):
        handler.json({"error":"invalid_medium"}, 400)
        return
    handle(handler, {"action": "import", "name": unquote(filename), "medium":medium,
                     "location":handler.one_header("X-SAID-Location")}, length=size)


def handle(handler, data, *, length=None):
    projects = handler.server.browser_projects
    if not projects or projects.read_only or handler.server.retiring.is_set():
        handler.json({"error": "read_only"}, 403)
        return
    if not _gate.acquire(False):
        handler.json({"error": _said_display_copy['ui.print_workspace.message_4'], "error_en": "The print studio is busy."}, 429)
        return
    try:
        try:
            raw = handler.rfile.read(length) if length else None
            if length:
                studio.check(len(raw) == length)
            from ..core import diagnostics
            from contextlib import nullcontext
            op = data.get("action") if isinstance(data, dict) else None
            activity = ("ocr" if op in ("ocr", "vertical", "bubbles", "line_readings")
                        else "translate" if op in ("translate", "batch", "backtranslate", "translate_title")
                        else "export" if op in ("export", "psd", "svg", "render") else "import" if raw else None)
            with (diagnostics.job("translate" if activity=="translate" else "print")
                  if activity else nullcontext()) as run:
                if run:
                    run.step(activity)
                result = action(
                    projects,
                    data,
                    binary=handler.one_header("Accept") == "application/octet-stream",
                    raw_input=raw,
                )
        except studio.MissingGlyph:
            handler.json(
                {
                    "error": _said_display_copy['ui.print_workspace.message_8'], "error_en": "Some characters are missing. Choose Automatic or another font."
                },
                422,
            )
        except (RegionOutsidePage, studio.BookMarkupError) as exc:
            handler.json({"error": str(exc), "error_en": exc.english}, 422)
        except TranslationUnavailable as exc:
            handler.json(
                {
                    **exc.details,
                    "error": _said_display_copy['ui.print_workspace.message_9'], "error_en": "Local translation unavailable. Check the model folder, checksums, language pair and text length."
                },
                422,
            )
        except OCRUnavailable:
            handler.json(
                {
                    "error": _said_display_copy['ui.print_workspace.message_10'], "error_en": "PP-OCRv6 is missing or could not be verified. Select its local folder under Models or edit manually."
                },
                422,
            )
        except Conflict:
            handler.json({"error": _said_display_copy['ui.print_workspace.message_11'], "error_en": "Version changed. Reopen the draft."}, 409)
        except ImportError:
            handler.json(
                {
                    "error": _said_display_copy['ui.print_workspace.message_12'], "error_en": "Install the texture SDK option for images and print-psd for PSD layers."
                },
                422,
            )
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            RuntimeError,
            OverflowError,
            OSError,
            sqlite3.Error,
            BadZipFile,
            ParseError,
            CompressionError,
            SyntaxError,
            RecursionError,
        ):
            handler.json(
                {
                    "error": _said_display_copy['ui.print_workspace.message_13'], "error_en": "Invalid file or input. Check the format, text fields and limits."
                },
                422,
            )
        else:
            if isinstance(result, tuple):
                body, ext, report = result
                headers = {"X-SAID-Extension": ext or "image"}
                if report:
                    headers["X-SAID-Pixel-Check"] = json.dumps(report)
                handler.reply(
                    body,
                    "application/octet-stream",
                    headers=headers,
                )
            else:
                handler.json(result)
    finally:
        _gate.release()
