"""Provision pinned local model artifacts without starting an engine."""
from dataclasses import dataclass
import json
from http.client import HTTPException
import os
from pathlib import Path
from threading import Lock
import shutil
from urllib.request import Request, build_opener
from uuid import uuid4

from .jobs import LOCK_GUARD, JobLockedError, project_lock, rename_exclusive, write_receipt
from .jobs import exclusive_rename_supported as asr_install_supported
from .pack_catalog import HTTPSOnly, plain_path, safe_relative_path
from .provenance import hash_file
from ..runtime_tune.runtime_tune import Q4_CODEC_RUNTIME_SHA256, Q4_CODEC_SPEC_SHA256


@dataclass(frozen=True)
class Artifact:
    filename: str
    size: int
    sha256: str
    url: str


_REVISION = "060acc8e5d9e5d16baf647c775dfe1a1438f5f35"
_FILENAME = "drama-3-backbone-8bit-experts-Q4_K_S.gguf"
_DRAMA_Q4 = Artifact(
    _FILENAME, 24_603_394_560,
    "4ffc1028e0133497a551c5661a6b709639c4ac0da38b8d421ee51f52ab4b0574",
    f"https://huggingface.co/Jmica/Drama-3-GGUF/resolve/{_REVISION}/{_FILENAME}",
)
_RUNTIME_SHA256 = "bd34b670211fa325b5ac28d9d1085e09067df627cc01c37d728321113e5b771f"
_SPEC_SHA256 = "046ac79804b8d7c5e6247e693a55aa3171559e56acf78cea6b79f795147a382e"


# LFS metadata from https://huggingface.co/api/models/Jmica/Drama-3-GGUF/tree/060acc8e5d9e5d16baf647c775dfe1a1438f5f35
DRAMA_REPO = "Jmica/Drama-3-GGUF"


def _variant(suffix, size, digest):
    filename = f"drama-3-backbone-{suffix}.gguf"
    return Artifact(filename, size, digest, f"https://huggingface.co/{DRAMA_REPO}/resolve/{_REVISION}/{filename}")


SPEECH_REPO = "sakasegawa/drama-3-GGUF"
SPEECH_REVISION = "9a01354d04ab6eb521bc9cdfc56ab6824c474af2"


def _speech(quant, size, digest):
    filename = f"Drama-35B-A3B-v3-{quant}.gguf"
    return Artifact(filename, size, digest, f"https://huggingface.co/{SPEECH_REPO}/resolve/{SPEECH_REVISION}/{filename}")


DRAMA_VARIANTS = {
    "q4": _DRAMA_Q4,
    "q3": _variant("8bit-experts-Q3_K_S", 20_325_204_480,
                   "c3f86b7e831e05769f21561950d6604d48edda684aa123b7ca763314fc5a6223"),
    "q2": _variant("8bit-experts-Q2_K", 17_053_647_360,
                   "5cb86588eff6404f4482830cfd3d69713f27115c02530a29f772535262fb7826"),
    "q4-compact": _variant("4bit-experts-Q4_K_S", 23_371_670_016,
                           "5f71c8b52dc50ceaeb4c1fc99ba30db1333c0fbbaa4d6934fa6c7c7a3c9d3f62"),
    "q4-f32": _variant("8bit-F32-routers-experts-Q4_K_S", 24_665_239_072,
                       "d0da72ffdbba62965c92653ed40d0851ccc80f335de02bc7d8a7c61b305c9011"),
    "q4-bf16": _variant("8bit-F32-routers-BF16-embed-head-experts-Q4_K_S", 25_634_025_024,
                        "415e20ee598f51409864517b8e8b5efd51e50c45583a37c8ffaa70952fa15bd5"),
    "q4-speech": _speech("Q4_K", 20_787_264_352,
                    "2a57b14c9b208a2ff833ab7305b920ca8f154ad807004a52d96a86a90a55523e"),
    "q5": _speech("Q5_K", 25_206_848_608,
                    "3a26462bf34e504df5026193563910338be3140e243a516e1b8661e18037c21a"),
    "q6": _speech("Q6_K", 29_902_656_896,
                    "bb232b7ac08cffc5cd5f21a69e37bdbf198351c45433fd57e156992da934f9fe"),
    "q8": _speech("Q8_0", 38_465_601_376,
                    "db0b1f195b4e49183ef5aa84de8af78bb8f873bcdab73ef60931598bc7b95da8"),
    "f16": _speech("F16", 71_612_483_232,
                    "99f63d2f1d5c6af1b113518f74bab17fdcbcf306c6c4bed40669f665092d3491"),
}


def drama_presets():
    pins = []
    for key, item in DRAMA_VARIANTS.items():
        speech = item.filename.startswith("Drama-35B-A3B-v3-")
        repo, revision = (SPEECH_REPO, SPEECH_REVISION) if speech else (DRAMA_REPO, _REVISION)
        pin = {"id": key, "repository": repo, "revision": revision, "standard": key == "q4",
               "folder": f"said-drama3-{key}-{revision[:12]}", **vars(item)}
        if speech:
            pin["label"] = item.filename.removesuffix(".gguf").split("-")[-1] + " · speech.cpp"
        pins.append(pin)
    return pins


class _Blocked(RuntimeError):
    """Report one machine-readable provisioning outcome."""


def _identity(path):
    info = plain_path(path)
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class PinnedDownload:
    """One exact artifact in a caller-owned, locked directory."""

    def __init__(self, artifact):
        self._artifact = artifact
        self._verified = {}
        self.progress = None
        self.partial_identity = None

    def _verify(self, path, sha256, failure, size=None):
        try:
            before = _identity(path)
            if size is not None and before[2] != size:
                raise _Blocked(failure)
            if self._verified.get((path, sha256)) == before:
                return before
            if hash_file(path) != sha256 or _identity(path) != before:
                raise _Blocked(failure)
        except (OSError, ValueError) as error:
            raise _Blocked(failure) from error
        self._verified[path, sha256] = before
        return before

    @staticmethod
    def fingerprint_gguf(path):
        before = _identity(path)
        with path.open("rb") as stream:
            if stream.read(4) != b"GGUF":
                raise ValueError("not a GGUF file")
        digest = hash_file(path)
        if _identity(path) != before:
            raise ValueError("model changed")
        return digest, before

    @staticmethod
    def stamp(path):
        return _identity(path)

    def verify_local(self, path):
        item = self._artifact
        return self._verify(path, item.sha256, "model_pin_mismatch", item.size)

    @staticmethod
    def unchanged(path, stamp):
        return _identity(path) == stamp

    def _download(self, final):
        artifact = self._artifact
        partial = final.with_suffix(final.suffix + ".part")
        offset = _identity(partial)[2] if os.path.lexists(partial) else 0
        if offset > artifact.size:
            self._quarantine(partial)
            raise _Blocked("partial_size_mismatch")
        if offset < artifact.size:
            if shutil.disk_usage(final.parent).free < artifact.size - offset:
                raise _Blocked("insufficient_disk_space")
            self._transfer(partial, offset)
        try:
            identity = self._verify(partial, artifact.sha256, "download_hash_mismatch", artifact.size)
        except _Blocked:
            self._quarantine(partial)
            raise
        # The shared SDK lock serializes publishers of this digest directory.
        if os.path.lexists(final) or _identity(partial) != identity:
            raise _Blocked("download_identity_changed")
        if asr_install_supported():
            rename_exclusive(partial, final)
        else:
            partial.rename(final)
        published = _identity(final)
        if published[:4] != identity[:4]:
            raise _Blocked("download_identity_changed")
        self._verified[final, artifact.sha256] = published

    def _transfer(self, partial, offset):
        span = self._artifact.size - offset
        headers = {"Accept-Encoding": "identity", "User-Agent": "SAID"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        request = Request(self._artifact.url, method="GET", headers=headers)
        try:
            with self._open(request) as response:
                if offset and response.getcode() != 206:
                    raise _Blocked("resume_not_supported")
                if offset and response.headers.get("Content-Range") != (
                        f"bytes {offset}-{self._artifact.size - 1}/{self._artifact.size}"):
                    raise _Blocked("resume_range_mismatch")
                if not offset and response.getcode() != 200:
                    raise _Blocked("download_status_invalid")
                if response.headers.get("Content-Encoding", "identity") != "identity":
                    raise _Blocked("download_encoding_invalid")
                length = response.headers.get("Content-Length")
                if length is not None and (not length.isdecimal() or int(length) != span):
                    raise _Blocked("download_size_mismatch")
                with partial.open("ab" if offset or os.path.lexists(partial) else "xb") as handle:
                    if self.partial_identity is not None:
                        opened = os.fstat(handle.fileno())
                        if ((opened.st_dev, opened.st_ino) != self.partial_identity or opened.st_nlink != 1
                                or opened.st_size != offset):
                            raise _Blocked("download_identity_changed")
                    while span:
                        chunk = response.read(min(1024 * 1024, span))
                        if not chunk:
                            raise _Blocked("download_interrupted")
                        handle.write(chunk)
                        span -= len(chunk)
                        if self.progress:
                            self.progress(self._artifact.size - span)
                    has_extra = bool(response.read(1))
                    if not has_extra:
                        handle.flush()
                        os.fsync(handle.fileno())
                if has_extra:
                    self._quarantine(partial)
                    raise _Blocked("download_size_mismatch")
        except HTTPException as error:
            raise _Blocked("download_interrupted") from error

    def _open(self, request):
        return build_opener(HTTPSOnly()).open(request, timeout=30)

    @staticmethod
    def _quarantine(partial):
        partial.rename(partial.with_name(f"{partial.name}.invalid-{uuid4().hex}"))


def install_drama(parent, key, progress):
    """Resume only SAID-owned partials. Do not select or run the downloaded model."""
    item = DRAMA_VARIANTS[key]
    pin = next(row for row in drama_presets() if row["id"] == key)
    if not asr_install_supported() or parent != parent.resolve() or parent == parent.parent:
        raise _Blocked("invalid_destination")
    parent.mkdir(parents=True, exist_ok=True)
    plain_path(parent, directory=True)
    guard = parent / ("." + pin["folder"] + ".lock")
    guard.mkdir(exist_ok=True)
    plain_path(guard, directory=True)
    if os.path.lexists(guard / LOCK_GUARD) and plain_path(guard / LOCK_GUARD).st_nlink != 1:
        raise _Blocked("invalid_destination")
    target = parent / pin["folder"]
    stage = guard / "pending"
    with project_lock(guard, "drama3-download", write_status=False):
        if os.path.lexists(target):
            raise FileExistsError(target)
        final = stage / item.filename
        owner = stage / "said-install.json"
        partial = final.with_suffix(".gguf.part")
        if not os.path.lexists(stage):
            stage.mkdir()
            with partial.open("xb"):
                pass
            write_receipt(owner, {"schema":"said.drama3.install.v1", "model":pin,
                                  "identity":list(_identity(partial)[:2])}, create_only=True)
        plain_path(stage, directory=True)
        if (stage.resolve() != stage or plain_path(owner).st_size > 8192
                or plain_path(owner).st_nlink != 1):
            raise _Blocked("invalid_destination")
        managed = final if os.path.lexists(final) else partial
        identity = _identity(managed)
        receipt = json.loads(owner.read_text(encoding="utf-8"))
        if not isinstance(receipt, dict) or not isinstance(receipt.pop("written_at", None), str):
            raise FileExistsError(stage)
        if (receipt != {"schema":"said.drama3.install.v1", "model":pin, "identity":list(identity[:2])}
                or not identity[1] or plain_path(managed).st_nlink != 1
                or set(stage.iterdir()) != {owner, managed}):
            raise FileExistsError(stage)
        download = PinnedDownload(item)
        download.progress = progress
        download.partial_identity = identity[:2]
        progress(identity[2])
        try:
            if managed == partial:
                download._download(final)
            download._verify(final, item.sha256, "download_hash_mismatch", item.size)
        except _Blocked as exc:
            if str(exc) in ("download_hash_mismatch", "partial_size_mismatch", "download_size_mismatch"):
                rename_exclusive(stage, guard / ("rejected-" + uuid4().hex))
            raise
        if (_identity(final)[:2] != identity[:2] or plain_path(final).st_nlink != 1
                or set(stage.iterdir()) != {owner, final} or stage.resolve() != stage):
            raise _Blocked("download_identity_changed")
        rename_exclusive(stage, target)
        return target / item.filename


class AlphaModelReadiness(PinnedDownload):
    """Host-owned provider. Call prepare_standard outside the HTTP request thread."""

    def __init__(self, models_root, runtime, spec, *, installed_model=None, allow_download=False):
        artifact = _DRAMA_Q4
        if installed_model is not None:
            try:
                size = _identity(Path(installed_model))[2]
                matches = [item for item in DRAMA_VARIANTS.values() if item.size == size]
                if len(matches) == 1:
                    artifact = matches[0]
            except (OSError, ValueError):
                pass
        super().__init__(artifact)
        if (runtime is None) != (spec is None):
            raise ValueError("the Drama 3 runtime and model spec must be configured together")
        self._runtime = (Path(runtime), _RUNTIME_SHA256) if runtime is not None else None
        self._spec = (Path(spec), _SPEC_SHA256) if spec is not None else None
        self._models_root = Path(models_root)
        self._installed_model = Path(installed_model) if installed_model is not None else None
        self._allow_download = allow_download
        self._prepare_lock = Lock()
        self._preview = None
        self._reason = "unmeasured"

    @property
    def filename(self):
        return self._artifact.filename

    def for_locations(self, *, existing=None, destination=None, install=False):
        return type(self)(destination or self._models_root,
                          self._runtime[0] if self._runtime else None, self._spec[0] if self._spec else None,
                          installed_model=None if install else existing or self._installed_model,
                          allow_download=install)

    @property
    def artifact(self):
        return self._artifact

    def checked_model(self):
        return self._preview if self.model_file_available() else None

    def model_file_available(self):
        try:
            return self._preview is not None and _identity(self._preview) == self._verified.get(
                (self._preview, self._artifact.sha256))
        except (OSError, RuntimeError, ValueError):
            return False

    def __call__(self):
        """Project the existing WebUI model_status_provider contract."""
        status = self.status()["standard"]
        return {"standard": status["state"]}

    def status(self):
        state = "unavailable"
        reason = self._reason
        preview = self._preview
        if preview is not None:
            if self._runtime is None:
                return {"standard": {"state": "unavailable", "reason": "runtime_unconfigured"}}
            try:
                if all(_identity(path) == self._verified.get((path, pin)) for path, pin in
                       ((preview, self._artifact.sha256), self._runtime, self._spec)):
                    return {"standard": {"state": "available", "reason": "verified"}}
            except (OSError, RuntimeError, ValueError):
                pass
            reason = "artifact_changed"
        if reason in {"unmeasured", "checking", "downloading"}:
            state = "unmeasured"
        return {"standard": {"state": state, "reason": reason}}

    def preview_inputs(self):
        """Supply the exact checked model, executable and spec to the existing worker."""
        if self.status()["standard"]["state"] != "available":
            raise _Blocked("model_not_ready")
        return self._preview, self._runtime[0], self._spec[0]

    def benchmark_inputs(self, model):
        """Use only previously verified runtime components with a separate benchmark model."""
        if not self._runtime or self._runtime[1] != Q4_CODEC_RUNTIME_SHA256 or self._spec[1] != Q4_CODEC_SPEC_SHA256:
            raise _Blocked("runtime_pin_mismatch")
        for path, digest in (self._runtime, self._spec):
            if self._verified.get((path, digest)) != _identity(path):
                raise _Blocked("runtime_pin_mismatch")
        return model, self._runtime[0], self._spec[0]

    def _verify_supported_runtime(self):
        path, expected = self._runtime
        try:
            self._verify(path, expected, "runtime_pin_mismatch")
        except _Blocked:
            alternate = Q4_CODEC_RUNTIME_SHA256 if expected == _RUNTIME_SHA256 else _RUNTIME_SHA256
            self._verify(path, alternate, "runtime_pin_mismatch")
            self._runtime = path, alternate
            self._spec = self._spec[0], (
                Q4_CODEC_SPEC_SHA256 if alternate == Q4_CODEC_RUNTIME_SHA256 else _SPEC_SHA256
            )

    def prepare_standard(self):
        """Check installed bytes first, then provision only the pinned public artifact."""
        if not self._prepare_lock.acquire(blocking=False):
            return self.status()
        try:
            return self._prepare()
        finally:
            self._prepare_lock.release()

    def _prepare(self):
        if self.status()["standard"]["state"] == "available" or (
                self._runtime is None and self.model_file_available()):
            return self.status()
        self._preview = None
        self._reason = "checking"
        artifact = self._artifact
        directory = self._models_root / artifact.sha256
        final = directory / artifact.filename
        try:
            if self._runtime is not None:
                self._verify_supported_runtime()
                self._verify(*self._spec, "spec_pin_mismatch")
            if self._installed_model is not None:
                # A missing or changed explicit selection must not switch to the cached default.
                self._verify(self._installed_model, artifact.sha256, "model_pin_mismatch", artifact.size)
                self._preview = self._installed_model
                self._reason = "verified"
                return self.status()
            if os.path.lexists(final):
                self._verify(final, artifact.sha256, "model_pin_mismatch", artifact.size)
                self._preview = final
                self._reason = "verified"
                return self.status()
            if not self._allow_download:
                raise _Blocked("download_disabled")

            if self._models_root.absolute() != self._models_root.resolve():
                raise _Blocked("model_cache_alias")
            self._models_root.mkdir(parents=True, exist_ok=True)
            plain_path(self._models_root, directory=True)
            directory.mkdir(exist_ok=True)
            plain_path(directory, directory=True)
            with project_lock(directory, "alpha-model-download", write_status=False):
                if not os.path.lexists(final):
                    self._reason = "downloading"
                    self._download(final)
                self._verify(final, artifact.sha256, "model_pin_mismatch", artifact.size)
            self._preview = final
            self._reason = "verified"
        except _Blocked as error:
            self._reason = str(error)
        except JobLockedError:
            self._reason = "download_in_progress"
        except (OSError, ValueError, RuntimeError, HTTPException):
            self._reason = "provisioning_failed"
        return self.status()

# Official repository tree and LFS metadata:
# https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120
ASR_REPO = "Systran/faster-whisper-small"
ASR_REVISION = "536b0662742c02347bc0e980a01041f333bce120"
ASR_FOLDER = "faster-whisper-small-" + ASR_REVISION[:12]
ASR_ARTIFACTS = tuple(
    Artifact(name, size, digest, f"https://huggingface.co/{ASR_REPO}/resolve/{ASR_REVISION}/{name}")
    for name, size, digest in (
        ("config.json", 2370, "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
        ("tokenizer.json", 2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
        ("vocabulary.txt", 459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
        ("model.bin", 483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"),
    )
)


def asr_preset():
    return {"repository": ASR_REPO, "revision": ASR_REVISION, "folder": ASR_FOLDER,
            "bytes": sum(item.size for item in ASR_ARTIFACTS),
            "files": [vars(item).copy() for item in ASR_ARTIFACTS]}


def install_asr(parent, progress=None):
    return _install_snapshot(parent, ASR_FOLDER, ASR_ARTIFACTS, asr_preset(), "asr", progress)


REVERB_REPO = "software-mansion/Reverb-TTS"
REVERB_REVISION = "9e9eb5673cded5a27d7731cbe52c7c9ff568e2b2"
_REVERB_FILES = (
    ("config.json", 5388, "8218d107ed7c44e82b4571973ea9143e1ecc224c7cd6aac9472619d561abe6b6"),
    ("model/chat_template.jinja", 4168, "a55ee1b1660128b7098723e0abcd92caa0788061051c62d51cbe87d9cf1974d8"),
    ("model/safetensors/fp16/config.json", 5388, "6a0f423b21c8cfc6eab92434e8eb2e43f36f0f03abeef2496e98b5f41d32240f"),
    ("model/safetensors/fp16/model.safetensors", 594498000, "aa9c3c265ec65af3593686b85ff8b57f16d6e538892ab48a7256b354e6327805"),
    ("model/safetensors/fp32/config.json", 5388, "8218d107ed7c44e82b4571973ea9143e1ecc224c7cd6aac9472619d561abe6b6"),
    ("model/safetensors/fp32/model.safetensors", 1188966480, "ffa26b9994a0c3c0edcf1c8d722422d10140a2430e6028ee8e3fc790ed3df0d9"),
    ("model/tokenizer.json", 2170389, "11a8be5d2c46fe27ff15450e91c3cfdfc7b9949f2de8612ae2991d865c51b5fc"),
    ("model/tokenizer_config.json", 533, "49f78845596a82bf15c83673794bdf9f76f812b11f60ab6a2239d9be65b00676"),
)


def reverb_preset(precision):
    """Local weights and tokenizer only. The optional speech host supplies the decoder."""
    if precision not in ("fp16", "fp32"):
        raise ValueError("invalid_model_setup")
    files = [vars(Artifact(name, size, digest, f"https://huggingface.co/{REVERB_REPO}/resolve/{REVERB_REVISION}/{name}"))
             for name, size, digest in _REVERB_FILES
             if not name.startswith("model/safetensors/") or f"/{precision}/" in name]
    return {"id": precision, "repository": REVERB_REPO, "revision": REVERB_REVISION,
            "folder": f"said-reverb-{precision}-{REVERB_REVISION[:12]}", "license": "CC BY-NC 4.0",
            "files": files, "bytes": sum(item["size"] for item in files)}


def install_reverb(parent, precision, progress):
    pin = reverb_preset(precision)
    return _install_snapshot(parent, pin["folder"], [Artifact(**item) for item in pin["files"]],
                             pin, "reverb", progress)


def texture_folder(pin):
    folder = f"said-{pin['id']}-{pin['revision'][:12]}"
    if "/" in folder or not safe_relative_path(folder) or not pin["files"]:
        raise ValueError("invalid_model_setup")
    return folder


def install_texture(parent, pin, progress):
    artifacts = [Artifact(**{k: row[k] for k in ("filename", "sha256", "size", "url")})
                 for row in pin["files"]]
    return _install_snapshot(parent, texture_folder(pin), artifacts, pin, "texture", progress)


def _check_download_receipt(path, expected):
    info = plain_path(path)
    if info.st_nlink != 1 or info.st_size > 512 * 1024:
        raise _Blocked("invalid_destination")
    recorded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(recorded, dict) or not isinstance(recorded.pop("written_at", None), str) or recorded != expected:
        raise _Blocked("download_identity_changed")


def _texture_stage(guard, artifacts, pin, kind="texture"):
    """Keep the ownership record outside the directory published to the user."""
    stage = guard / "pending"
    fresh = not os.path.lexists(stage)
    if fresh:
        stage.mkdir()
    root = plain_path(stage, directory=True)
    if stage.resolve() != stage or not root.st_ino:
        raise _Blocked("invalid_destination")
    owner = guard / f"pending-{root.st_dev:x}-{root.st_ino:x}.json"
    expected = {"schema": f"said.{kind}.pending.v1", "model": pin,
                "root": [root.st_dev, root.st_ino], "files": {}}
    directories = set()
    files = set()
    remaining = 0
    for artifact in artifacts:
        path = stage / artifact.filename
        directory = stage
        for part in Path(artifact.filename).parts[:-1]:
            directory /= part
            if fresh and directory not in directories:
                directory.mkdir()
            plain_path(directory, directory=True)
            directories.add(directory)
        part = path.with_suffix(path.suffix + ".part")
        if fresh:
            with part.open("xb"):
                pass
        managed = path if os.path.lexists(path) else part
        info = plain_path(managed)
        if not info.st_ino or info.st_nlink != 1 or info.st_size > artifact.size:
            raise _Blocked("download_identity_changed")
        expected["files"][artifact.filename] = [info.st_dev, info.st_ino]
        files.add(managed)
        remaining += artifact.size - info.st_size
    if fresh:
        write_receipt(owner, expected, create_only=True)
    _check_download_receipt(owner, expected)
    receipt = stage / "said-install.json"
    if not remaining and os.path.lexists(receipt):
        _check_download_receipt(receipt, {"schema": f"said.{kind}.install.v1", **pin})
        files.add(receipt)
    found = {entry for base in (stage, *directories) for entry in base.iterdir()}
    if found != files | directories:
        raise _Blocked("download_identity_changed")
    return stage, expected, remaining


def _install_snapshot(parent, folder, artifacts, preset, kind, progress):
    """Publish a complete new snapshot. Never merge with or resume a user directory."""
    names = set()
    for artifact in artifacts:
        name = artifact.filename.casefold()
        if (not safe_relative_path(artifact.filename) or name in names or name == "said-install.json"
                or not artifact.url.startswith("https://") or artifact.size <= 0
                or len(artifact.sha256) != 64 or any(c not in "0123456789abcdef" for c in artifact.sha256)):
            raise ValueError("invalid_model_setup")
        names.add(name)
    if not asr_install_supported():
        raise _Blocked("no_exclusive_rename")
    if not parent.is_absolute() or parent != parent.resolve() or parent == parent.parent:
        raise _Blocked("invalid_destination")
    parent.mkdir(parents=True, exist_ok=True)
    plain_path(parent, directory=True)
    target = parent / folder
    guard = parent / (".said-" + folder + ".lock")
    guard.mkdir(exist_ok=True)
    plain_path(guard, directory=True)
    if os.path.lexists(guard / LOCK_GUARD) and plain_path(guard / LOCK_GUARD).st_nlink != 1:
        raise _Blocked("invalid_destination")
    with project_lock(guard, kind + "-download", write_status=False):
        if os.path.lexists(target):
            raise FileExistsError(target)
        resume = kind in ("texture", "reverb", "asr", "tiger", "media")
        remaining = sum(a.size for a in artifacts)
        if resume:
            stage, ownership, remaining = _texture_stage(guard, artifacts, preset, kind)
        if shutil.disk_usage(parent).free < remaining:
            raise _Blocked("insufficient_disk_space")
        if not resume:
            stage = parent / (f".said-{kind}-" + uuid4().hex)
            stage.mkdir()
        directories = set()
        def verify_tree():
            pending = [stage]
            observed = set()
            while pending:
                directory = pending.pop()
                plain_path(directory, directory=True)
                for entry in directory.iterdir():
                    if entry in directories:
                        pending.append(entry)
                    elif entry in stamps:
                        observed.add(entry)
                    else:
                        raise _Blocked("download_identity_changed")
            if stage.resolve() != stage or observed != set(stamps):
                raise _Blocked("download_identity_changed")

        stamps = {}
        completed = 0
        for artifact in artifacts:
            if not resume:
                verify_tree()
            path = stage / artifact.filename
            directory = stage
            for part in Path(artifact.filename).parts[:-1]:
                directory /= part
                if directory not in directories:
                    if not resume:
                        directory.mkdir()
                    directories.add(directory)
                plain_path(directory, directory=True)
            download = PinnedDownload(artifact)
            if progress:
                download.progress = lambda done, base=completed: progress(base + done)
            if resume:
                download.partial_identity = tuple(ownership["files"][artifact.filename])
                managed = path if os.path.lexists(path) else path.with_suffix(path.suffix + ".part")
                if _identity(managed)[:2] != download.partial_identity or plain_path(managed).st_nlink != 1:
                    raise _Blocked("download_identity_changed")
            try:
                if resume and managed == path:
                    download._verify(path, artifact.sha256, "download_hash_mismatch", artifact.size)
                    if progress:
                        progress(completed + artifact.size)
                else:
                    download._download(path)
            except _Blocked as exc:
                if resume and str(exc) in ("download_hash_mismatch", "partial_size_mismatch", "download_size_mismatch"):
                    rejected = guard / ("rejected-" + uuid4().hex)
                    rename_exclusive(stage, rejected)
                raise
            completed += artifact.size
            stamps[path] = download._verified[path, artifact.sha256]
            if resume and (stamps[path][:2] != download.partial_identity or plain_path(path).st_nlink != 1):
                raise _Blocked("download_identity_changed")
        receipt = stage / "said-install.json"
        metadata = {"schema": f"said.{kind}.install.v1", **preset}
        if resume and os.path.lexists(receipt):
            _check_download_receipt(receipt, metadata)
        else:
            write_receipt(receipt, metadata, create_only=True)
        stamps[receipt] = _identity(receipt)
        verify_tree()
        if any(_identity(path) != stamp for path, stamp in stamps.items()):
            raise _Blocked("download_identity_changed")
        if resume:
            root = plain_path(stage, directory=True)
            if [root.st_dev, root.st_ino] != ownership["root"]:
                raise _Blocked("download_identity_changed")
        rename_exclusive(stage, target)
        return target
