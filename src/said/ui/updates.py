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


PUBLISHER = "9f13216cd986aed1010d4ed83e20c2300fd9869d2026125666e61ed471059a9a"
CHANNEL = "https://raw.githubusercontent.com/Nebelklang/SAID/main/UPDATE.json"


def signed_channel(raw):
    record = json.loads(raw)
    if not isinstance(record,dict) or set(record)!={"version","digest","signature"} or not all(
            isinstance(v,str) for v in record.values()):
        raise ValueError("update metadata")
    version, digest = record["version"], record["digest"]
    order(version)
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("update digest")
    message = ("SAID-update-v1\n"+version+"\n"+digest+"\n").encode("ascii")
    ed25519_verifier(PUBLISHER)(message,bytes.fromhex(record["signature"]))
    return version,digest


def source_archive(version):
    """Authenticate all member names and bytes before creating any files."""
    candidate,digest = signed_channel(fetch(CHANNEL,2048))
    if candidate != version:
        raise ValueError("channel changed")
    raw=fetch("https://codeload.github.com/Nebelklang/SAID/zip/refs/heads/main",LIMIT)
    output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive, zipfile.ZipFile(output,"w") as clean:
        entries=archive.infolist()
        if len(entries)>6000 or sum(f.file_size for f in entries)>4*LIMIT:
            raise ValueError("archive")
        files={}
        for member in entries:
            if member.is_dir():
                continue
            root,sep,name=member.filename.partition("/")
            if (not sep or root.lower()!="said-main" or not name or name in files
                    or stat.S_ISLNK(member.external_attr>>16)):
                raise ValueError("member")
            files[name]=archive.read(member)
        record=files.pop("UPDATE.json",b"")
        if signed_channel(record)!=(version,digest):
            raise ValueError("channel changed")
        manifest=files.pop("MANIFEST.sha256",b"")
        canonical="".join(hashlib.sha256(files[n]).hexdigest()+"  "+n+"\n" for n in sorted(files))
        if (any("\n" in n or "\r" in n for n in files) or
                hashlib.sha256(canonical.encode()).hexdigest()!=digest):
            raise ValueError("signed inventory mismatch")
        if len(manifest)>2**20:
            raise ValueError("manifest size")
        # Carry the exact original manifest and signed record through normal verification.
        files["UPDATE.json"]=record
        expected="".join(hashlib.sha256(files[n]).hexdigest()+"  "+n+"\n" for n in sorted(files))
        if manifest.replace(b"\r\n",b"\n")!=expected.encode():
            raise ValueError("channel manifest mismatch")
        files["MANIFEST.sha256"]=manifest
        for name,data in files.items():
            clean.writestr(name,data)
    return output.getvalue()


def check():
    if os.environ.get("SAID_UPDATE_PUBLIC_KEY")==PUBLISHER:
        version,_=signed_channel(fetch(CHANNEL,2048))
        return version if order(version)>order(__version__) else None
    rows = json.loads(fetch("https://api.github.com/repos/nebelklang/SAID/releases?per_page=30", 2**20))
    if not isinstance(rows,list):
        raise ValueError("release list")
    best = __version__
    for row in rows:
        if not isinstance(row, dict):
            continue
        tag = row.get("tag_name")
        if row.get("draft") or not isinstance(tag, str) or not tag.startswith("v") or (row.get("prerelease") and order(__version__)[3]==3):
            continue
        try:
            if order(tag[1:])>order(best):
                best = tag[1:]
        except ValueError:
            continue
    return best if best!=__version__ else None


def auto_enabled():
    from said.core.packs import store_path
    from .workspaces import document
    if os.environ.get("SAID_UPDATE_RECOVERY")=="1":
        try:
            set_auto(False)
        except (OSError,ValueError):
            return False
        os.environ.pop("SAID_UPDATE_RECOVERY",None)
        return False
    try:
        return document(store_path().parent, "release-sync.json", {}).get("auto") is True
    except (OSError, ValueError, AttributeError):
        return False


def set_auto(value):
    from said.core.packs import store_path
    from said.core.jobs import write_receipt
    from .workspaces import local_path
    if type(value) is not bool or value and not auto_supported():
        raise ValueError("unsupported")
    write_receipt(local_path(store_path().parent, "release-sync.json"), {"auto":value})


def can_rollback():
    return bool(os.environ.get("SAID_SETUP_BACK") and os.environ.get("SAID_SETUP_SIGNAL")
                and os.environ.get("SAID_SETUP_HOME"))


def enabled():
    return (os.name=="nt" and os.environ.get("SAID_SETUP_FEATURES") in ("text","speech","studio")
            and all(os.environ.get(k) for k in ("SAID_SETUP_HOME","SAID_SETUP_SOURCE","SAID_SETUP_PYTHON","SAID_SETUP_SIGNAL"))
            and re.fullmatch("[0-9a-fA-F]{64}", os.environ.get("SAID_UPDATE_PUBLIC_KEY","")) is not None)


def auto_supported():
    return enabled() and os.environ.get("SAID_SETUP_DEFERRED")=="1"


def _reserved(part):
    import ntpath
    return ntpath.isreserved(part) if hasattr(ntpath,"isreserved") else PureWindowsPath(part).is_reserved()


def inventory(root):
    raw = (root/"MANIFEST.sha256").read_bytes()
    if len(raw)>2**20:
        raise ValueError("manifest size")
    result = {}
    seen = {"manifest.sha256"}
    for row in raw.decode("utf-8").splitlines():
        digest, sep, name = row.partition("  ")
        if (not sep or not re.fullmatch("[a-f0-9]{64}", digest) or name.casefold() in seen
                or any(p in ("",".","..") or p.endswith((" ",".")) or _reserved(p)
                       or re.search(r'[\\:<>|?*"\x00-\x1f]',p) for p in name.split("/"))):
            raise ValueError("manifest entry")
        seen.add(name.casefold())
        result[name] = digest
    if len(result)>4999 or not {"setup_said.py","pyproject.toml","src/said/__init__.py"} <= result.keys():
        raise ValueError("incomplete")
    return result


def verify(root, previous=None, exact=False):
    from .workspaces import local_path
    entries = inventory(root)
    if exact:
        actual = {f.relative_to(root).as_posix() for f in root.rglob("*") if f.is_file()}
        if actual - {"MANIFEST.sha256"} - entries.keys():
            raise ValueError("unexpected file")
    reuse = {digest:name for name,digest in inventory(previous).items()} if previous else {}
    size = 0
    for name,digest in entries.items():
        path = local_path(root,name)
        if not path.exists() and digest in reuse:
            source = local_path(previous,reuse[digest])
            if not source.is_file() or source.stat().st_size>4*LIMIT-size:
                raise ValueError("invalid base")
            path.parent.mkdir(parents=True,exist_ok=True)
            with source.open("rb") as src, path.open("xb") as dst:
                shutil.copyfileobj(src,dst)
        size += path.stat().st_size
        if size>4*LIMIT or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError("file mismatch")


def unpack(blob, dest, version, previous=None):
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        files = archive.infolist()
        if len(files)>5000 or sum(f.file_size for f in files)>4*LIMIT:
            raise ValueError("archive")
        seen = set()
        for f in files:
            parts = f.filename.removesuffix("/").split("/")
            if (any(p in ("",".","..") or p.endswith((" ",".")) or _reserved(p)
                    or re.search(r'[\\:<>|?*"\x00-\x1f]',p) for p in parts)
                    or stat.S_ISLNK(f.external_attr>>16) or f.filename.casefold() in seen):
                raise ValueError("member")
            seen.add(f.filename.casefold())
            if not f.is_dir():
                path = dest.joinpath(*parts)
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open("xb") as out:
                    out.write(archive.read(f))
    verify(dest,previous,exact=True)
    import tomllib
    with (dest/"pyproject.toml").open("rb") as stream:
        if tomllib.load(stream)["project"]["version"] != version:
            raise ValueError("version mismatch")


def prepared_pin(name):
    root = Path(os.environ["SAID_SETUP_HOME"])/name
    return hashlib.sha256((root/"MANIFEST.sha256").read_bytes()).hexdigest()


def check_prepared(name,pin):
    if prepared_pin(name)!=pin:
        raise ValueError("Changed update candidate")
    verify(Path(os.environ["SAID_SETUP_HOME"])/name)


def publish(name, pin=None, *, deferred=False):
    base = Path(os.environ["SAID_SETUP_HOME"])
    if deferred and (name == "rollback" or os.environ.get("SAID_SETUP_PINNED") != "1"):
        raise ValueError("Unsupported deferred update")
    if name != "rollback":
        check_prepared(name, pin)
        if os.environ.get("SAID_SETUP_PINNED") == "1":
            name += "\n" + pin
            if deferred:
                name += "\ndeferred"
    signal = base / os.environ["SAID_SETUP_SIGNAL"]
    tmp = signal.with_suffix(".tmp")
    with tmp.open("x", encoding="ascii") as out:
        out.write(name)
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(signal)


def signed(url):
    signature = fetch(url+".sig",64)
    blob = fetch(url,LIMIT)
    ed25519_verifier(os.environ["SAID_UPDATE_PUBLIC_KEY"])(blob,signature)
    return blob


def prepare(version):
    if not enabled() or order(version)<=order(__version__):
        raise ValueError("unsupported")
    url = f"https://github.com/nebelklang/SAID/releases/download/v{version}/SAID-{version}.zip"
    from urllib.error import HTTPError
    previous = Path(os.environ["SAID_SETUP_SOURCE"])
    pin = hashlib.sha256((previous/"MANIFEST.sha256").read_bytes()).hexdigest()
    if os.environ.get("SAID_UPDATE_PUBLIC_KEY")==PUBLISHER:
        blob,previous = source_archive(version),None
    else:
        try:
            blob = signed(url[:-4]+"-from-"+pin+".zip")
        except HTTPError as exc:
            if exc.code != 404:
                raise
            blob,previous = signed(url),None
    base = Path(os.environ["SAID_SETUP_HOME"])
    dest = Path(tempfile.mkdtemp(prefix="release-",dir=base))
    try:
        unpack(blob,dest,version,previous)
        verified_pin = prepared_pin(dest.name)
        subprocess.run([os.environ["SAID_SETUP_PYTHON"],"-I","-B",str(dest/"setup_said.py"),
                        "--check","--features",os.environ["SAID_SETUP_FEATURES"]],
                       check=True, cwd=dest, env=dict(os.environ, SAID_SETUP_APPROVED="1"),
                       stdin=subprocess.DEVNULL,timeout=1800)
        check_prepared(dest.name, verified_pin)
        return dest.name, verified_pin
    except BaseException:
        shutil.rmtree(dest,ignore_errors=True)
        raise
