"""Mod archive built from the finished takes of a work package.

The command only writes the archive file and never touches a game folder.
Copying the archive into a game is the user's own step.
"""
import json
import os
from pathlib import Path
import tempfile
import zipfile

from said.core.provenance import hash_bytes, hash_file
from said.review.files import read_stable_bytes

from said.game.package import MAX_BYTES, SCHEMA
from said.game.zip_assets import _safe

TAKE_EXTENSIONS = (".wav", ".mp3", ".ogg", ".flac")
MAX_TAKE = 64 * 1024 * 1024
STORED = (".mp3", ".ogg", ".flac")
OUTPUT = (".pk3", ".zip")
STAMP = (1980, 1, 1, 0, 0, 0)


MEDIA = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".flac": "audio/flac", ".aiff": "audio/aiff"}


def matches_audio_container(extension, data):
    if extension == ".wav":
        return data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    if extension == ".mp3":
        return data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] >> 5 == 7)
    if extension == ".ogg":
        return data[:4] == b"OggS"
    if extension == ".flac":
        return data[:4] == b"fLaC"
    return data[:4] == b"FORM" and data[8:12] == b"AIFF"


def is_linked(path):
    return path.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(path)


def find_takes(package):
    folder = package / "takes"
    found = {}
    if is_linked(folder) or not folder.is_dir():
        return found
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() in TAKE_EXTENSIONS and not is_linked(path) and path.is_file():
            found.setdefault(path.stem, []).append(path)
    return found


def read_take(path, *, max_bytes=None):
    if is_linked(path.parent) or is_linked(path):
        raise ValueError("Linked take")
    limit = path.stat().st_size if max_bytes is None else max_bytes
    data = read_stable_bytes(path, limit=limit)
    extension = path.suffix.lower()
    if is_linked(path.parent) or is_linked(path) or not matches_audio_container(extension, data):
        raise ValueError("Unreadable take")
    return data, MEDIA[extension]


def publish_new(source, target):
    """Expose a complete sibling file without replacing an existing target."""
    if os.name == "nt":
        source.rename(target)
    else:
        # Keep the staged name when no no-replace rename is available.
        os.link(source, target)


def _extension(name):
    base = name.rsplit("/", 1)[-1]
    return base[base.rfind("."):].lower() if "." in base else ""


def delivery_issue(item, files):
    """Classify filenames without reading take payloads."""
    deliver = item.get("deliver") or {}
    if not isinstance(deliver, dict):
        raise ValueError("Invalid package delivery")
    if deliver.get("kind") not in ("replace_member", "add_member"):
        return "unresolved"
    member = deliver.get("member")
    if not isinstance(member, str) or not member or not _safe(member) or "\\" in member:
        raise ValueError("Unsafe member path in package")
    if len(files) > 1:
        return "multiple"
    if not files:
        return "missing_take"
    if files[0].suffix.lower() != _extension(member):
        return "needs_conversion"
    return None


def required_extension(item):
    extension = _extension(item["deliver"]["member"])
    return extension if extension in TAKE_EXTENSIONS else None


class WaveMismatch(ValueError):
    """The target or take cannot be delivered on the same WAV grid."""


def overlay_take(source):
    if isinstance(source, bytes):
        return source
    return read_take(source, max_bytes=MAX_TAKE)[0]


def prepare_wave(original, path, pin, member, review, *, pcm_only=False, adapt_wav=False):
    import io
    import wave

    from said.review.audio import _decode_pcm, overlay_grid

    take = overlay_take(path)
    if hash_bytes(take) != pin:
        raise ArchiveChanged("Changed take")
    try:
        target, source = overlay_grid(original), overlay_grid(take)
        if pcm_only and target[0] != 1:
            raise ValueError("Expected integer PCM")
        if source == target:
            return path, pin, len(take)
        if (not adapt_wav or target[:2] != (1,16) or target[3:] not in ((1,4),(2,3))
                or source[3:] not in ((1,4),(2,3))):
            raise ValueError("Unsupported target grid")
        from .voice_wav import pcm16
        _, samples, _ = _decode_pcm(path,take)
        output = pcm16(samples, source[2], source[3], target[2], target[3],
                       max_frames=(MAX_TAKE-44)//(target[3]*2))
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as stream:
            stream.setparams((target[3],2,target[2],0,"NONE",""))
            stream.writeframes(output)
        data = buffer.getvalue()
        if overlay_grid(data) != target or len(data)>MAX_TAKE:
            raise ValueError("Unexpected output WAV")
    except ValueError as exc:
        raise WaveMismatch("Incompatible WAV or unsupported conversion") from exc
    if data == original:
        raise ValueError("No audio change after conversion")
    digest = hash_bytes(data)
    converted = review.setdefault("conversions", [])
    if review.get("converted_bytes",0)+len(data)>128*1024*1024:
        raise WaveMismatch("Converted audio exceeds memory budget")
    review["converted_bytes"] = review.get("converted_bytes",0)+len(data)
    review["payload_bytes"] += len(data) - len(take)
    if review["payload_bytes"] > MAX_BYTES:
        raise WaveMismatch("Converted audio exceeds package budget")
    row = {"member":member,"source":list(source),"target":list(target),"sha256":digest}
    converted.append(row)
    review["revision"] = hash_bytes((review["revision"]+json.dumps(row,sort_keys=True)).encode())
    return data,digest,len(data)


class ArchiveChanged(ValueError):
    """The reviewed package or take selection changed."""


def _plan_archive(package_dir, allow_extension_change, max_bytes, max_clip, *, godot=False, unreal=False, scope=None):
    package = Path(package_dir).resolve()
    manifest = package / "package.json"
    try:
        if is_linked(manifest):
            raise ValueError("Linked package manifest")
        raw = manifest.read_bytes()
        document = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError("Package file is not readable") from error
    if not isinstance(document, dict) or document.get("schema") != SCHEMA or not isinstance(document.get("items"), list):
        raise ValueError("Not a work package")
    if scope is not None:
        container, expected = scope
        if not (godot or unreal) or document != expected:
            raise ArchiveChanged("Package changed while grouping")
        document = {**document, "items": [item for item in document["items"]
                                          if item["deliver"]["container"] == container]}
    native = {}
    for key, active, option in (("godot_base", godot, "--godot-base"), ("unreal_base", unreal, "--unreal-base")):
        pins = [item[key] for item in document["items"] if isinstance(item, dict) and key in item]
        if active:
            if (not pins or len(pins) != len(document["items"])
                    or any(not isinstance(pin, str) or pin != pins[0] for pin in pins)):
                raise ValueError("Expected a single base for " + option)
            native[key] = pins[0]
        elif pins:
            raise ValueError("Use said game mod with " + option)
    takes = find_takes(package)
    skipped = {"missing_take": 0, "needs_conversion": 0, "unresolved": 0}
    members = {}
    seen = set()
    payload = 0
    for item in document["items"]:
        if not isinstance(item, dict) or not isinstance(item.get("line"), str):
            raise ValueError("Invalid package line")
        found = takes.get(item["line"], [])
        issue = delivery_issue(item, found)
        if issue == "multiple":
            raise ValueError("More than one take for line " + item["line"])
        if issue and not (issue == "needs_conversion" and allow_extension_change):
            skipped[issue] += 1
            continue
        deliver = item["deliver"]
        member = deliver["member"]
        if issue == "needs_conversion":
            member = member[:len(member) - len(_extension(member))] + found[0].suffix.lower()
        if member in seen:
            raise ValueError("Duplicate member path " + member)
        seen.add(member)
        data, _ = read_take(found[0], max_bytes=min(max_clip, found[0].stat().st_size))
        digest = hash_bytes(data)
        if (deliver["kind"] == "replace_member" and member == deliver["member"]
                and digest == item.get("target_sha256")):
            skipped["unchanged"] = skipped.get("unchanged", 0) + 1
            continue
        payload += len(data)
        if payload > max_bytes:
            raise ValueError("Changed payload exceeds byte budget")
        members[member] = (item["line"], found[0], digest, len(data))
    if not members and scope is None:
        if skipped.get("unchanged"):
            raise ValueError("No changed takes")
        raise ValueError("No finished takes")
    binding = {"schema": "said.mod.review.v1", "package": str(package), "manifest": hash_bytes(raw),
               "extension_change": allow_extension_change, "skipped": skipped,
               "members": [[key, line, path.name, pin, size] for key, (line, path, pin, size) in sorted(members.items())]}
    revision = hash_bytes(json.dumps(binding, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    return members, {**native, "members": len(members), "total": len(document["items"]), "payload_bytes": payload,
                     "skipped": skipped, "revision": revision, "examples": sorted(members)[:5]}


def preview_archive(package_dir):
    return _plan_archive(package_dir, False, MAX_BYTES, MAX_TAKE)[1]


def build_archive(package_dir, out_file, *, allow_extension_change=False,
                  max_bytes=MAX_BYTES, max_clip=MAX_TAKE, expected_revision=None):
    package = Path(package_dir).resolve()
    requested = Path(out_file)
    target = requested.parent.resolve() / requested.name
    if target.suffix.lower() not in OUTPUT:
        raise ValueError("Archive name must end in .pk3 or .zip")
    if os.path.lexists(target):
        raise ValueError("Output file already exists")
    if not target.parent.is_dir():
        raise ValueError("Parent of the output file does not exist")
    if any(target.is_relative_to(package / name) for name in ("source", "takes")):
        raise ValueError("Output must not be inside the source or takes folder")
    members, review = _plan_archive(package, allow_extension_change, max_bytes, max_clip)
    if expected_revision is not None and review["revision"] != expected_revision:
        raise ArchiveChanged("Archive inputs changed")
    payload, skipped = review["payload_bytes"], review["skipped"]
    digests = {}
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}-", suffix=".pending",
                                     delete=False) as stage:
        pending = Path(stage.name)
        with zipfile.ZipFile(stage, "w") as archive:
            for member in sorted(members):
                info = zipfile.ZipInfo(member, STAMP)
                info.compress_type = zipfile.ZIP_STORED if _extension(member) in STORED else zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                _, path, expected, length = members[member]
                data, _ = read_take(path, max_bytes=length)
                if hash_bytes(data) != expected:
                    raise ValueError("Take changed during export")
                archive.writestr(info, data)
                digests[member] = expected
            from said.core.render_mark import archive_comment

            archive.comment = archive_comment(
                {"workflow": "game-overlay", "members": len(digests),
                 "allow_extension_change": bool(allow_extension_change)}, digests)
        stage.flush()
        os.fsync(stage.fileno())
        size = stage.tell()
    digest = hash_file(pending)
    try:
        publish_new(pending, target)
    except FileExistsError as exc:
        raise ValueError("Output file already exists") from exc
    return {"schema": "said.game.mod.v1", "out": str(out_file), "members": len(members), "bytes": size,
            "sha256": digest, "skipped": skipped, "member_sha256": digests, "payload_bytes": payload,
            "items": [{"line": members[member][0], "member": member} for member in sorted(members)]}
