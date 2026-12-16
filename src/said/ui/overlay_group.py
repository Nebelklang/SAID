"""A reviewed chapter spanning multiple native game archives."""
import hashlib
import json
import os
import secrets
from unicodedata import normalize

from said.core.jobs import rename_exclusive
from said.core.provenance import hash_bytes, hash_file
from said.game import mod


def groups(document, key):
    result = {}
    seen = set()
    lines = set()
    for item in document["items"]:
        deliver = item.get("deliver")
        if (not isinstance(deliver, dict) or deliver.get("kind") != "replace_member"
                or not all(isinstance(deliver.get(k), str) and deliver[k] for k in ("container", "member"))
                or not isinstance(item.get(key), str) or item["line"] in lines):
            raise ValueError("Incomplete native overlay")
        lines.add(item["line"])
        address = normalize("NFC", deliver["member"]).casefold()
        if address in seen:
            raise ValueError("Multiple takes at one address")
        seen.add(address)
        group = result.setdefault(deliver["container"], [])
        if group and group[0][key] != item[key]:
            raise ValueError("Conflicting original hashes")
        group.append(item)
    if not 1 <= len(result) <= 32:
        raise ValueError("Unsupported number of archives")
    return result


def _review(catalog, game_id, folder, document, grouped, writer, unreal):
    parts, paths = [], {}
    skipped = {"missing_take": 0, "needs_conversion": 0, "unresolved": 0, "unchanged": 0}
    total = 0
    ext = "pak" if unreal else "pck"
    for index, (container, items) in enumerate(sorted(grouped.items()), 1):
        base = catalog.overlay_source(game_id, {"items": items}, unreal=unreal)
        paths[container] = base
        review = writer.preview_overlay(folder, base, scope=(container, document))
        total += review["payload_bytes"]
        if total > mod.MAX_BYTES:
            raise ValueError("Chapter exceeds size limit")
        for reason, count in review["skipped"].items():
            skipped[reason] += count
        name = f"voices-{index:02d}.{ext}" if review["members"] else None
        parts.append({**review, "container": container, "output": name})
    if not total:
        raise ValueError("No changed takes")
    return {"format": ext, "parts": parts, "total": len(document["items"]), "payload_bytes": total,
            "members": sum(row["members"] for row in parts), "skipped": skipped,
            "examples": [name for row in parts for name in row["examples"]][:5],
            "revision": hash_bytes(json.dumps(parts, sort_keys=True).encode())}, paths


class _Compare:
    """Compare the real writer's byte stream without staging another copy."""

    def __init__(self, stream):
        self.stream = stream
        self.digest = hashlib.sha256()
        self.position = 0

    def tell(self):
        return self.position

    def write(self, data):
        view = memoryview(data)
        for start in range(0, len(view), 1024 * 1024):
            chunk = view[start:start + 1024 * 1024]
            if self.stream is not None and self.stream.read(len(chunk)) != chunk:
                raise mod.ArchiveChanged("Existing output differs")
        self.digest.update(view)
        self.position += len(view)
        return len(view)


def existing_single(folder, original, writer, suffix, revision):
    """Derive the name from current bytes before trusting any existing output."""
    if not any(folder.parent.glob(folder.name + "-????????????" + suffix)):
        return None
    sink = _Compare(None)
    review = writer.replay_overlay(sink, folder, original, revision, None)
    digest = sink.digest.hexdigest()
    path = folder.with_name(folder.name + "-" + digest[:12] + suffix)
    if not os.path.lexists(path):
        return None
    if (mod.is_linked(path) or not path.is_file() or path.stat().st_size != sink.tell()
            or hash_file(path) != digest or writer.preview_overlay(folder, original) != review):
        raise mod.ArchiveChanged("Existing output or source differs")
    return {"name": path.name, "members": review["members"], "bytes": sink.tell(), "skipped": review["skipped"]}


def _verify(path, writer, folder, base, part, scope):
    if mod.is_linked(path) or not path.is_file():
        raise mod.ArchiveChanged("Expected a regular existing overlay")
    with path.open("rb") as stream:
        sink = _Compare(stream)
        writer.replay_overlay(sink, folder, base, part["revision"], scope)
        if stream.read(1):
            raise mod.ArchiveChanged("Trailing bytes in existing overlay")
        return sink.digest.hexdigest()


def export(catalog, game_id, folder, document, grouped, writer, unreal, preview, revision):
    args = catalog, game_id, folder, document, grouped, writer, unreal
    review, paths = _review(*args)
    if preview:
        return review
    if review["revision"] != revision:
        raise mod.ArchiveChanged("Chapter changed")
    target = folder.with_name(folder.name + "-" + revision[:12] + "-mods")
    reuse = os.path.lexists(target)
    stage = target if reuse else folder.with_name("." + secrets.token_hex(12) + ".pending")
    if reuse:
        if mod.is_linked(stage) or not stage.is_dir():
            raise mod.ArchiveChanged("Existing group unavailable")
    else:
        stage.mkdir(mode=0o700)
    files = {}
    for part in review["parts"]:
        name = part["output"]
        if not name:
            continue
        key = part["container"]
        if reuse:
            files[name] = _verify(stage / name, writer, folder, paths[key], part, (key, document))
        else:
            result = writer.build_overlay(folder, paths[key], stage / name,
                                          expected_revision=part["revision"], scope=(key, document))
            files[name] = result["sha256"]
    if _review(*args)[0] != review:
        raise mod.ArchiveChanged("Inputs changed during build")
    receipt = {"schema": "said.overlay.group.v1", "review": review, "files": files, "runtime_overlay": "unverified"}
    manifest = json.dumps(receipt, indent=2).replace("\n", os.linesep).encode()
    if not reuse:
        with (stage / "receipt.json").open("xb") as stream:
            stream.write(manifest)
    pins = {**files, "receipt.json": hash_bytes(manifest)}
    if (mod.is_linked(stage) or {p.name for p in stage.iterdir()} != pins.keys()
            or any(mod.is_linked(stage / name) or not (stage / name).is_file()
                   or hash_file(stage / name) != pin for name, pin in pins.items())):
        raise mod.ArchiveChanged("Output changed during build")
    size = sum((stage / name).stat().st_size for name in files)
    summary = {"name": target.name, "members": review["members"], "bytes": size, "skipped": review["skipped"],
               "files": sorted(files)}
    if reuse:
        return {**summary, "reused": True}
    rename_exclusive(stage, target)
    return summary
