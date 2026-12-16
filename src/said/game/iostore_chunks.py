"""Selected unprotected IoStore chunks. Disk names are always validated chunk IDs."""
import json
import os
import re
import subprocess
import uuid
from pathlib import Path

from said.core.capabilities import decode
from said.core.jobs import rename_exclusive
from said.core.provenance import hash_bytes, hash_file
from said.game import unreal_iostore as io
from said.game.loose_assets import _safe
from said.game.mod import is_linked
from said.game.unreal_index import Cursor
from said.review.files import read_stable_bytes

RETOC = "a145f3557ec60b163ed1b78b2f380232d2753fa30350c8013c98e171db3ae7e7"
SCHEMA = "said.iostore.work.v1"
VERSIONS = {2: "DirectoryIndex", 3: "PartitionSize", 4: "PerfectHash", 5: "PerfectHashWithOverflow",
            6: "OnDemandMetaData", 7: "RemovedOnDemandMetaData", 8: "ReplaceIoChunkHashWithIoHash"}
NONE = 0xffffffff
LIMIT = 64 * 1024 * 1024
TOTAL = 4 * LIMIT
KEY = re.compile("[0-9a-f]{24}")


def _paths(data, count):
    if not data:
        return "../../../", {}
    cur = Cursor(data)
    mount = cur.text()
    if not mount.startswith("../../../") or not mount.endswith("/") or (mount != "../../../" and not _safe(mount[9:-1])):
        raise ValueError("Unsupported IoStore mount")

    def length():
        n = cur.number()
        if n > 250000:
            raise ValueError("IoStore index too large")
        return n

    dirs = [cur.unpack("<4I") for _ in range(length())]
    files = [cur.unpack("<3I") for _ in range(length())]
    strings = [cur.text() for _ in range(length())]
    cur.finish()
    if any(not _safe(s) or "/" in s for s in strings):
        raise ValueError("Invalid directory segment")
    seen_dirs, seen_files, paths, unique = set(), set(), {}, set()
    todo = [(0, "")]
    while todo:
        node, parent = todo.pop()
        if node >= len(dirs) or node in seen_dirs:
            raise ValueError("Invalid directory tree")
        seen_dirs.add(node)
        name, child, sibling, current = dirs[node]
        if (node == 0 and (name != NONE or sibling != NONE)) or (node and name >= len(strings)):
            raise ValueError("Invalid directory name")
        folder = parent + strings[name] + "/" if node else ""
        if len(folder) > 4096:
            raise ValueError("Directory path too long")
        if sibling != NONE:
            todo.append((sibling, parent))
        if child != NONE:
            todo.append((child, folder))
        while current != NONE:
            if current >= len(files) or current in seen_files:
                raise ValueError("Invalid file chain")
            seen_files.add(current)
            name, current, item = files[current]
            if name >= len(strings) or item >= count or item in paths:
                raise ValueError("Invalid chunk mapping")
            path = mount + folder + strings[name]
            if path.casefold() in unique:
                raise ValueError("Ambiguous chunk mapping")
            paths[item] = path
            unique.add(path.casefold())
    if len(seen_dirs) != len(dirs) or len(seen_files) != len(files):
        raise ValueError("Orphan directory entries")
    return mount, paths


class Container:
    def __init__(self, path):
        self.path = Path(path)
        fields = {}
        raw = read_stable_bytes(self.path, limit=LIMIT)
        info = io.inspect(self.path, details=fields, snapshot=raw)
        if info["state"] != "layout":
            raise ValueError("IoStore layout unavailable: " + info["state"])
        self.pin = hash_bytes(raw)
        self.version = info["version"]
        self.fields = fields
        self.parts = info["parts"]
        count = info["chunks"]
        offset = fields["prefix"]
        end = offset + info["blocks"] * 12
        self.table = memoryview(raw)[offset:end]
        directory = end + fields["methods"] * fields["width"]
        meta = directory + fields["directory"]
        stride = 24 if self.version >= 8 else 33
        if count > 250000 or meta + stride * count != len(raw):
            raise ValueError("Unsupported IoStore metadata layout")
        self.mount, paths = _paths(raw[directory:meta], count)
        self.entries = {}
        for i in range(count):
            at = io.HEADER + i * 12
            key = raw[at:at+12].hex()
            pos = io.HEADER + count * 12 + i * 10
            start = int.from_bytes(raw[pos:pos+5], "big")
            size = int.from_bytes(raw[pos+5:pos+10], "big")
            digest = raw[meta+i*stride:meta+i*stride+20]
            if key in self.entries or not size:
                raise ValueError("Duplicate or empty IoStore chunk")
            self.entries[key] = (start, size, digest, paths.get(i))

    def read(self, key):
        from blake3 import blake3

        start, size, expected, _ = self.entries[key]
        if size > LIMIT:
            raise ValueError("IoStore chunk too large")
        result = bytearray()
        while len(result) < size:
            index, within = divmod(start + len(result), self.fields["block_size"])
            row = self.table[12*index:12*index+12]
            if len(row) != 12 or row[11] or row[5:8] != row[8:11]:
                raise ValueError("Only stored IoStore blocks are supported")
            part, pos = divmod(int.from_bytes(row[:5], "little"), self.fields["part_size"])
            amount = min(size - len(result), int.from_bytes(row[5:8], "little") - within)
            if amount <= 0 or part >= self.parts:
                raise ValueError("Invalid UCAS range")
            path = io.partition(self.path, part)
            if pos + within + amount > io._regular_size(path):
                raise ValueError("Truncated UCAS")
            with path.open("rb") as stream:
                stream.seek(pos + within)
                chunk = stream.read(amount)
            if len(chunk) != amount:
                raise ValueError("Short UCAS read")
            result.extend(chunk)
        if blake3(result).digest()[:20] != expected:
            raise ValueError("IoStore chunk digest mismatch")
        return bytes(result)


def _selection(container, ids):
    if (not 0 < len(ids) <= 256 or any(not isinstance(key, str) or not KEY.fullmatch(key)
                                       or key not in container.entries for key in ids) or len(set(ids)) != len(ids)):
        raise ValueError("Select 1 to 256 unique chunk IDs from this TOC")
    if sum(container.entries[key][1] for key in ids) > TOTAL:
        raise ValueError("Selection exceeds 256 MiB")


def _tool(path, *args):
    if not path or is_linked(path) or not path.is_file() or hash_file(path) != RETOC:
        raise ValueError("Requires the verified retoc 0.1.5 Windows executable")
    try:
        subprocess.run([str(path.resolve()), *map(str, args)], check=True, timeout=180, cwd=path.resolve().parent,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError("IoStore tool did not finish successfully") from exc


def _write(path, data):
    with path.open("xb") as file:
        if file.write(data) != len(data):
            raise ValueError("Incomplete write")


def _changes(container, work, receipt, chunks=None):
    paths, changed = {}, {}
    total = 0
    for key, pin in receipt["chunks"].items():
        if hash_bytes(container.read(key)) != pin:
            raise ValueError("Original chunk differs from work receipt")
        path = work / "chunks" / key
        if is_linked(path.parent) or is_linked(path):
            raise ValueError("Linked replacement")
        data = read_stable_bytes(path, limit=min(LIMIT, TOTAL - total))
        if not data:
            raise ValueError("Empty replacement")
        digest = hash_bytes(data)
        if digest == pin:
            continue
        total += len(data)
        original_path = container.entries[key][3]
        if original_path:
            paths[key] = original_path
        changed[key] = digest
        if chunks is not None:
            _write(chunks / key, data)
    return paths, changed


def _pack(container, work, stage, receipt, tool, expected):
    inputs = stage.with_suffix(".inputs")
    chunks = inputs / "chunks"
    chunks.mkdir(parents=True)
    paths, changed = _changes(container, work, receipt, chunks)
    if not changed:
        raise ValueError("No changed chunks")
    if expected is not None and revision(changed) != expected:
        raise ValueError("Edits changed after preview")
    manifest = {"version": VERSIONS[container.version], "mount_point": container.mount, "chunk_paths": paths}
    _write(inputs / "manifest.json", json.dumps(manifest).encode())
    target = stage / "patch.utoc"
    _tool(tool, "pack-raw", inputs, target)
    _tool(tool, "verify", target)
    result = Container(target)
    if (result.version != container.version or result.mount != container.mount
            or result.entries.keys() != changed.keys()):
        raise ValueError("Unexpected output index")
    for key, pin in changed.items():
        if result.entries[key][3] != paths.get(key) or hash_bytes(result.read(key)) != pin:
            raise ValueError("Changed output path or data")
    for key, pin in receipt["chunks"].items():
        path = work / "chunks" / key
        if hash_bytes(container.read(key)) != pin:
            raise ValueError("Original chunk changed during build")
        if (is_linked(work) or is_linked(path.parent) or is_linked(path)
                or hash_bytes(read_stable_bytes(path, limit=LIMIT)) != changed.get(key, pin)):
            raise ValueError("Replacement changed during build")
    return {"schema": "said.iostore.patch.v1", "toc_sha256": container.pin, "chunks": changed,
            "output_sha256": result.pin, "ucas_sha256": hash_file(target.with_suffix(".ucas")),
            "runtime_overlay": "unverified"}


def revision(changed):
    return hash_bytes(json.dumps(changed, sort_keys=True).encode())


def run(args, *, pin=None, selection=None, preview=False, expected=None):
    container = Container(args.toc)
    if pin is not None and container.pin != pin:
        raise ValueError("Index changed after selection")
    if not args.out:
        if args.work or args.chunk or args.retoc or args.offset < 0 or not 1 <= args.limit <= 500:
            raise ValueError("Specify --out for extraction or packing")
        query = getattr(args, "query", "").casefold()
        matches = [k for k, row in container.entries.items() if not query or query in k
                   or query in (row[3] or "").casefold()]
        keys = matches[args.offset:args.offset + args.limit]
        return {"schema": "said.iostore.list.v1", "toc_sha256": container.pin, "version": container.version,
                "total": len(matches), "entries": [
                    {"id": k, "bytes": container.entries[k][1], "path": container.entries[k][3]} for k in keys]}
    if args.offset or args.limit != 100 or bool(args.work) != bool(args.retoc) or (args.work and args.chunk):
        raise ValueError("Choose either --chunk or --work and --retoc")
    try:
        import blake3  # noqa: F401
    except ImportError as exc:
        raise ValueError("Install the iostore extra for BLAKE3 verification") from exc
    target = args.out.parent.resolve() / args.out.name
    if (not target.parent.is_dir() or os.path.lexists(target) or target.is_relative_to(args.toc.resolve().parent)
            or (args.work and target.is_relative_to(args.work.resolve()))):
        raise ValueError("Choose a new output folder outside the source and work folders")
    stage = target.with_name("." + uuid.uuid4().hex + ".pending")
    if args.work:
        work = args.work
        manifest = work / "receipt.json"
        if is_linked(work) or is_linked(manifest):
            raise ValueError("Linked work folder")
        original = read_stable_bytes(manifest, limit=1024 * 1024)
        receipt = decode(original.decode("utf8"))
        if (not isinstance(receipt, dict) or receipt.get("schema") != SCHEMA or receipt.get("toc_sha256") != container.pin
                or not isinstance(receipt.get("chunks"), dict)):
            raise ValueError("Work receipt belongs to a different TOC")
        _selection(container, list(receipt["chunks"]))
        if selection is not None and sorted(receipt["chunks"]) != sorted(selection):
            raise ValueError("Selection changed")
        if preview:
            _, changed = _changes(container, work, receipt)
            return {"revision": revision(changed), "changed": sorted(changed)}
        stage.mkdir(mode=0o700)
        report = _pack(container, work, stage, receipt, args.retoc, expected)
        if is_linked(manifest) or read_stable_bytes(manifest, limit=1024 * 1024) != original:
            raise ValueError("Work receipt changed")
    else:
        _selection(container, args.chunk)
        stage.mkdir(mode=0o700)
        (stage / "chunks").mkdir()
        pins = {}
        for key in args.chunk:
            data = container.read(key)
            _write(stage / "chunks" / key, data)
            pins[key] = hash_bytes(data)
        report = {"schema": SCHEMA, "toc_sha256": container.pin, "chunks": pins}
    if hash_file(args.toc) != container.pin:
        raise ValueError("Source TOC changed")
    _write(stage / "receipt.json", json.dumps(report, indent=2).encode())
    rename_exclusive(stage, target)
    return report
