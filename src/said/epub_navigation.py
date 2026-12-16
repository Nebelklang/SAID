"""Resolve editable navigation labels to one translated heading. Never follow links."""

from bisect import bisect_left
from collections import Counter, defaultdict
from urllib.parse import unquote
from xml.parsers import expat

from said import print_studio as studio
from said.epub_reader import local
from said.epub_text import HEADINGS, compose

XML = "http://www.w3.org/XML/1998/namespace}"


def _bindings(raw, slots, ranges):
    """Match the byte runs from the validated EPUB index, including nested NCX entries."""
    parser = expat.ParserCreate("UTF-8", "}")
    stack = []
    ids = Counter()
    anchors = {}
    leading = defaultdict(list)
    titles = sorted(ranges)
    links = {}
    offsets = sorted(slots)
    unsafe = False
    heading_count = 0

    def start(name, attrs):
        nonlocal unsafe, heading_count
        tag = name.rsplit("}", 1)[-1].lower()
        if tag == "base" or XML + "base" in attrs:
            unsafe = True
        # Conflicting HTML and XML identifiers cannot prove a unique link
        # destination. Count both, but never offer either as this element's ID.
        names = {attrs[key] for key in ("id", XML + "id") if attrs.get(key)}
        ids.update(names)
        ident = next(iter(names)) if len(names) == 1 else None
        if tag in HEADINGS:
            heading_count += 1
        if tag == "content" and stack and stack[-1][0] == "navpoint":
            stack[-1][3].append(attrs.get("src", ""))
        stack.append(
            (
                tag,
                parser.CurrentByteIndex,
                ident,
                [attrs.get("href", "")] if tag == "a" else [],
                [],
                heading_count,
            )
        )

    def single_field(begin, end):
        pos = bisect_left(offsets, begin)
        if pos >= len(offsets) or offsets[pos] >= end:
            return None
        if pos + 1 < len(offsets) and offsets[pos + 1] < end:
            return None
        key, last = slots[offsets[pos]]
        return key if last <= end else None

    def close(name):
        tag, begin, ident, refs, labels, number = stack.pop()
        end = parser.CurrentByteIndex
        if tag in HEADINGS:
            pos = bisect_left(titles, begin)
            if pos < len(titles) and titles[pos] < end:
                key, last = ranges[titles[pos]]
                if last <= end:
                    if number == 1:
                        anchors[""] = key
                    if ident:
                        anchors[ident] = key
                    for parent in stack:
                        if parent[2] and parent[5] + 1 == number:
                            anchors[parent[2]] = key
                    for offset, anchor in leading[begin]:
                        if offset <= titles[pos]:
                            anchors[anchor] = key
        if tag == "a" and ident and ranges:
            parent = next((p for p in reversed(stack) if p[0] in HEADINGS), None)
            if parent:
                leading[parent[1]].append((end, ident))
        if tag == "navpoint" and len(refs) == len(labels) == 1:
            links[labels[0]] = refs[0]
        # A printed contents page may put the linked number and the unlinked
        # title in adjacent cells. Never pair labels from different rows.
        if tag == "tr" and len(labels) == 2 and len(refs) == 1:
            linked, href = refs[0]
            if linked and linked == labels[0] and labels[1]:
                links[tuple(labels)] = href
        if stack and stack[-1][0] == "tr":
            stack[-1][4].append(single_field(begin, end) if tag == "td" else None)
        if tag not in ("a", "navlabel"):
            return
        key = single_field(begin, end)
        if tag == "a" and refs[0]:
            parent = next((p for p in reversed(stack) if p[0] == "tr"), None)
            if parent is not None:
                parent[3].append((key, refs[0]))
        if key is None:
            return
        if tag == "a" and any(p[0] == "nav" for p in stack):
            links[key] = refs[0]
        if tag == "navlabel" and stack and stack[-1][0] == "navpoint":
            stack[-1][4].append(key)

    parser.StartElementHandler = start
    parser.EndElementHandler = close
    parser.Parse(raw, True)
    return ({} if unsafe else links), {
        a: k for a, k in anchors.items() if not a or ids[a] == 1
    }


def heading_index(doc, raw):
    """Rebuild roles from original XHTML without changing portable text mappings."""
    headings = {}
    studio.check(studio.hash_bytes(raw) == doc["sha256"])
    files = studio.archive(raw)
    _, _, layout, locations, extras, *_ = studio._epub_index(
        files,
        legacy=not doc.get("svg_text"),
        annotated=doc.get("annotated", False),
        headings=headings,
    )
    studio.check(layout == doc["epub"])
    if not doc.get("title_fields") and extras != doc["supplement"]:
        studio.check(
            {k: v for k, v in extras.items() if not k.startswith("document-title-")}
            == doc["supplement"]
        )
        doc["supplement"] = extras
    studio.check(extras == doc["supplement"])
    doc["title_fields"] = True
    return headings, files, layout, locations


def review(doc, fetch, *, start=None):
    """Review one heading or a page of changed headings using one source index."""
    headings, files, layout, locations = heading_index(doc, fetch(0))
    groups = defaultdict(list)
    for k in layout:
        if k in headings:
            groups[headings[k]].append(k)
    if start is None:
        key = str(doc["cursor"])
        studio.check(key in headings)
        selected = [headings[key]]
    else:
        edited = [
            k for k, fields in groups.items() if any(i in doc["edits"] for i in fields)
        ]
        studio.check(type(start) is int and 0 <= start <= len(edited))
        selected = edited[start : start + 12]
    slots = defaultdict(dict)
    for k, (resource, runs) in locations.items():
        if k.startswith(("nav-", "ncx-")) or k in layout:
            slots[resource][runs[0][0]] = (k, runs[-1][1])
    ranges = defaultdict(dict)
    for k in selected:
        fields = groups[k]
        ranges[layout[k]["path"]][locations[k][1][0][0]] = (
            k,
            locations[fields[-1]][1][-1][1],
        )
    anchors = {}
    references = []
    for path, fields in slots.items():
        links, targets = _bindings(files[path], fields, ranges.get(path, {}))
        anchors.update({(path, ref): key for ref, key in targets.items()})
        references.extend((path, k, href) for k, href in links.items())
    linked = defaultdict(list)
    for resource, k, href in references:
        if not href or len(href) > 2048:
            continue
        dest, _, fragment = href.partition("#")
        target = local(resource, dest) if dest else resource
        key = anchors.get((target, unquote(fragment)))
        if key is not None:
            linked[key].append((resource, k, href))
    results = []
    for k in selected:
        path = layout[k]["path"]
        result = _review(
            doc,
            layout,
            headings,
            groups[k],
            path,
            anchors.get((path, "")) == k,
            linked[k],
        )
        if start is None:
            return result
        results.append({**result, "cursor": int(k), "path": path})
    return {"groups": results, "total": len(edited), "start": start}


def _review(doc, layout, headings, keys, path, first, links):
    def caption(edits):
        return [compose(layout[k]["parts"], edits.get(k, [])) for k in keys]

    old, new = caption({}), caption(doc["edits"])
    original, title = " ".join(old), " ".join(new)
    result = {
        "title": title,
        "items": [],
        "lines": len(keys),
        "original_lines": sum(k not in doc["edits"] for k in keys),
    }
    if original == title or any(k in doc.get("pending", {}) for k in keys):
        return result
    if first:
        for field, info in doc["supplement"].items():
            if not field.startswith("document-title-") or info["path"] != path:
                continue
            text = info["parts"][0][1]
            current = compose(info["parts"], doc["edits"].get(field, []))
            # Keep a matching multiline title multiline. Other labels remain manual.
            if [s.strip() for s in text.split("\n")] == old:
                target = "\n".join(new)
            elif " ".join(text.split()) == " ".join(original.split()):
                target = title
            else:
                continue
            if current != target and target.strip() and len(target) <= 4096:
                result["items"].append(
                    {
                        "key": field,
                        "path": path,
                        "href": "",
                        "value": current,
                        "reason": "edited"
                        if current != text or any(doc["edits"].get(field, []))
                        else "",
                        "cells": [[field, target]],
                    }
                )
    for resource, k, href in links:
        table = isinstance(k, tuple)
        if table and (
            len(keys) != 2 or not all(i in layout and i not in headings for i in k)
        ):
            continue
        fields = k if table else (k,)
        expected, replacements = (old, new) if table else ([original], [title])
        columns = [(layout.get(i) or doc["supplement"][i])["parts"] for i in fields]
        values = [
            compose(parts, doc["edits"].get(i, []))
            for i, parts in zip(fields, columns, strict=True)
        ]
        changes = [
            [i, target]
            for i, value, target in zip(fields, values, replacements, strict=True)
            if value != target
        ]
        if not changes:
            continue
        if any(i in doc.get("pending", {}) for i in fields):
            reason = "pending"
        elif any(any(doc["edits"].get(i, [])) for i, _ in changes):
            reason = "edited"
        elif [compose(parts, []) for parts in columns] != expected:
            reason = "different"
        elif any(len(parts) != 1 for parts in columns):
            reason = "format"
        else:
            reason = ""
        item = {
            "key": fields[0],
            "path": resource,
            "href": href,
            "value": " · ".join(values),
            "reason": reason,
        }
        if table:
            item.update(table=True, cells=[] if reason else changes)
        result["items"].append(item)
        if len(result["items"]) == 64:
            return result
    return result
