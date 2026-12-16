"""Opt-in, signed, side-by-side updates for the Windows distribution."""
import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import tempfile
import urllib.request
import zipfile

from said import __version__
from said.core.pack_catalog import ed25519_verifier

LIMIT = 64 * 1024 * 1024


def order(version):
    m = re.fullmatch(r"(\d{1,6})\.(\d{1,6})\.(\d{1,6})(?:(a|b|rc)(\d{1,6}))?", version, re.ASCII)
    if not m:
        raise ValueError("version")
    return (*map(int,m.groups()[:3]), ("a","b","rc",None).index(m[4]), int(m[5] or 0))


def fetch(url, limit):
    with urllib.request.urlopen(url, timeout=15) as response:
        if not response.url.startswith("https://"):
            raise ValueError("transport")
        data = response.read(limit+1)
        if len(data)>limit:
            raise ValueError("size")
        return data


def check():
    rows = json.loads(fetch("https://api.github.com/repos/nebelklang/SAID/releases?per_page=30", 2**20))
    if not isinstance(rows,list):
        raise ValueError("release list")
    best = __version__
    for row in rows:
        tag = row["tag_name"]
        if row.get("draft") or not tag.startswith("v") or (row.get("prerelease") and order(__version__)[3]==3):
            continue
        try:
            if order(tag[1:])>order(best):
                best = tag[1:]
        except ValueError:
            continue
    return best if best!=__version__ else None


def enabled():
    return (os.name=="nt" and os.environ.get("SAID_SETUP_FEATURES") in ("text","speech","studio")
            and all(os.environ.get(k) for k in ("SAID_SETUP_HOME","SAID_SETUP_PYTHON","SAID_SETUP_SIGNAL"))
            and re.fullmatch("[0-9a-fA-F]{64}", os.environ.get("SAID_UPDATE_PUBLIC_KEY","")) is not None)


def unpack(blob, dest, version):
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        files = archive.infolist()
        if len(files)>5000 or sum(f.file_size for f in files)>4*LIMIT:
            raise ValueError("archive")
        seen = set()
        for f in files:
            parts = f.filename.removesuffix("/").split("/")
            if (any(p in ("",".","..") or p.endswith((" ",".")) or PureWindowsPath(p).is_reserved()
                    or re.search(r'[\\:<>|?*"\x00-\x1f]',p) for p in parts)
                    or stat.S_ISLNK(f.external_attr>>16) or f.filename.casefold() in seen):
                raise ValueError("member")
            seen.add(f.filename.casefold())
            if not f.is_dir():
                path = dest.joinpath(*parts)
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open("xb") as out:
                    out.write(archive.read(f))
    import tomllib
    with (dest/"pyproject.toml").open("rb") as stream:
        if tomllib.load(stream)["project"]["version"] != version:
            raise ValueError("version mismatch")
    if not (dest/"setup_said.py").is_file() or not (dest/"MANIFEST.sha256").is_file():
        raise ValueError("incomplete")


def prepare(version):
    if not enabled() or order(version)<=order(__version__):
        raise ValueError("unsupported")
    url = f"https://github.com/nebelklang/SAID/releases/download/v{version}/SAID-{version}.zip"
    signature = fetch(url+".sig",64)
    blob = fetch(url,LIMIT)
    ed25519_verifier(os.environ["SAID_UPDATE_PUBLIC_KEY"])(blob,signature)
    base = Path(os.environ["SAID_SETUP_HOME"])
    dest = Path(tempfile.mkdtemp(prefix="release-",dir=base))
    try:
        unpack(blob,dest,version)
        subprocess.run([os.environ["SAID_SETUP_PYTHON"],"-I","-B",str(dest/"setup_said.py"),
                        "--check","--features",os.environ["SAID_SETUP_FEATURES"]],
                       check=True, cwd=dest, env=dict(os.environ, SAID_SETUP_APPROVED="1"),
                       stdin=subprocess.DEVNULL,timeout=1800)
        signal = base / os.environ["SAID_SETUP_SIGNAL"]
        with signal.open("x", encoding="ascii") as out:
            out.write(dest.name)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        shutil.rmtree(dest,ignore_errors=True)
        raise
