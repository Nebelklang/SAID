"""Stable content fingerprints shared by receipts and decision bindings."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hash_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_generation(path: Path, metadata: os.stat_result) -> tuple:
    """Identify a cached file even after an in-place rewrite with restored mtime."""
    identity = (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns)
    if os.name != "nt":
        return (*identity, metadata.st_ctime_ns)
    # Windows path ctime can be the creation time. Read FILE_BASIC_INFO.ChangeTime
    # from a handle to the same file. On unsupported volumes use the content.
    import ctypes
    import msvcrt
    with path.open("rb") as stream:
        fd = stream.fileno()
        current = os.fstat(fd)
        if identity != (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns):
            raise ValueError("File changed before verification")
        info = (ctypes.c_int64 * 5)()
        read = ctypes.WinDLL("kernel32").GetFileInformationByHandleEx
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(fd))
        if read(handle, 0, ctypes.byref(info), ctypes.sizeof(info)) and info[3]:
            return (*identity, info[3])
    return (*identity, hash_file(path))


def require_sha256(actual: str, expected: str, *, subject: str = "Content") -> None:
    """Reject bytes whose measured digest differs from the expected fingerprint."""
    if actual != expected:
        raise ValueError(f"{subject} SHA-256 does not match the expected bytes")


def read_content(path: str | Path, *, expected_sha256: str | None = None,
                 max_bytes: int | None = None) -> bytes:
    """Read one snapshot, optionally bounded in size and pinned by SHA-256."""
    path = Path(path)
    if max_bytes is None:
        data = path.read_bytes()
    else:
        with path.open("rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            if size > max_bytes:
                raise ValueError(f"{path.name} is larger than the supported {max_bytes} bytes")
            data = handle.read(size + 1)
        if len(data) != size:
            raise ValueError(f"{path.name} changed size during the read")
    if expected_sha256 is not None:
        require_sha256(hash_bytes(data), expected_sha256)
    return data


def hash_json(value: object) -> str:
    return hash_bytes(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8"))
