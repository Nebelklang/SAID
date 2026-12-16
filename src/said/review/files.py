"""Bounded stable reads shared by audio and evidence imports."""
from __future__ import annotations

import os
import stat
from pathlib import Path


def _identity(metadata):
    return (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns)


def read_stable_bytes(path: Path, *, limit: int) -> bytes:
    """Reject nonregular inputs, oversized files and replacement during a read."""
    path = Path(path)
    before_path = path.stat()
    if not stat.S_ISREG(before_path.st_mode) or before_path.st_size > limit:
        raise ValueError("Input is not a regular file within the size limit")
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        # Windows path.stat and fstat expose different ctime semantics. Compare
        # ctime only between observations of the same handle.
        if _identity(before)[:4] != _identity(before_path)[:4]:
            raise ValueError("Input changed before reading")
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
    if (len(data) > limit or len(data) != before.st_size or
            _identity(before) != _identity(after) or _identity(after)[:4] != _identity(path.stat())[:4]):
        raise ValueError("Input changed while reading")
    return data
