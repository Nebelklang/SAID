"""Materialize just the checked sources used by the local Drama 3 target."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
from urllib.request import build_opener

from ..core.model_readiness import HTTPSOnly
from ..core.provenance import hash_file

SOURCE = Path(__file__).with_name("engine")
REVISION = "6135838ed688dcd91931369c23868ae97b46e295"
URL = "https://codeload.github.com/naokinkfj/drama3-lowmem/tar.gz/" + REVISION
ARCHIVE = "f33335a40461117d615830746a4d8c93bd098bbcbc9a24cb19f025a7fd80dbda"


def verified_archive(root, filename, url, digest, variable):
    """Allow offline installation only with the same digest as the official release."""
    override = os.getenv(variable)
    target = Path(override) if override else root / filename
    if not override and not target.exists():
        with tempfile.TemporaryDirectory(dir=root) as work:
            part = Path(work) / "download"
            with build_opener(HTTPSOnly()).open(url, timeout=90) as response, part.open("xb") as out:
                while data := response.read(1024 * 1024):
                    if out.tell() + len(data) > 160 * 1024**2:
                        raise ValueError("archive_too_large")
                    out.write(data)
            if hash_file(part) != digest:
                raise ValueError("upstream_hash_mismatch")
            part.replace(target)
    if hash_file(target) != digest:
        raise ValueError("upstream_hash_mismatch")
    return target


def archive(root):
    return verified_archive(root, REVISION + ".tar.gz", URL, ARCHIVE, "SAID_DRAMA_SOURCE_ARCHIVE")


def restore(name, data, entry):
    normalized = data.replace(b"\r\n", b"\n")
    if hashlib.sha256(normalized).hexdigest() != entry[0]:
        raise ValueError("upstream_file_changed")
    if len(entry) == 1:
        return normalized
    original = normalized.decode().splitlines(True)
    edits = (SOURCE / (name + ".patch")).read_text(encoding="utf-8")
    result = []
    cursor = offset = 0
    for start, end, size in entry[2]:
        result.extend(original[cursor:start])
        result.append(edits[offset:offset+size])
        cursor, offset = end, offset + size
    result.extend(original[cursor:])
    patched = "".join(result).encode()
    if offset != len(edits) or hashlib.sha256(patched).hexdigest() != entry[1]:
        raise ValueError("native_patch_changed")
    return patched


def materialize(root, destination):
    files = json.loads((SOURCE / "upstream.json").read_bytes())
    # No archive-controlled paths, links, permissions or build commands.
    with tarfile.open(archive(root), "r|gz") as upstream:
        for member in upstream:
            name = member.name.partition("/")[2]
            if name not in files or not member.isfile():
                continue
            data = restore(name, upstream.extractfile(member).read(), files.pop(name))
            target = destination / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(data)
    if files:
        raise ValueError("incomplete_upstream")
    shutil.copytree(SOURCE, destination, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("*.patch", "upstream.json"))
