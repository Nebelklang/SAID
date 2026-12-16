"""Content-bound reuse of complete, private MDX output folders."""

import hashlib
import json
import os

from ..core.pack_catalog import plain_path
from ..core.provenance import hash_bytes, hash_file
from ..game import mdx_worker as mdx, tiger_worker as tiger
from ..game.disc import stamp
from ..review.files import read_stable_bytes


class InvalidResult(ValueError):
    pass


def _check(condition):
    if not condition:
        raise ValueError("Invalid MDX result")


def identity(meta, first_pts, expected, pcm_sha, python, *, tiger_device=None):
    context = {
        "schema": "said.full-mdx.v1",
        "pcm": pcm_sha,
        "rate": meta["rate"],
        "channels": meta["channels"],
        "layout": meta.get("layout", ""),
        "index": meta["index"],
        "time_base": meta["time_base"],
        "first_pts": first_pts,
        "expected_frames": expected,
        "weights": mdx.WEIGHT_SHA,
        "config": mdx.CONFIG_SHA,
        "runtime": mdx.RUNTIME,
        "worker": hash_file(mdx.__file__),
    }
    if tiger_device:
        _check(tiger_device in ("cpu","cuda"))
        context.update(schema="said.full-tiger.v1",device=tiger_device,weights=tiger.PINS["tiger-dnr"][2],
                       config=tiger.PINS["tiger-dnr"][1],runtime=tiger.RUNTIME,separator=hash_file(tiger.__file__))
    if python and python.is_file():
        context["python"] = hash_file(python)
        site = python.parent.parent / "Lib" / "site-packages"
        context["packages"] = {
            f.parent.name: hash_file(f)
            for prefix in ("audio_separator", "torch", "numpy", "soxr", "soundfile")
            for f in site.glob(prefix + "-*.dist-info/RECORD")
        }
    return context


def destination(base, context):
    encoded = json.dumps(context, sort_keys=True, separators=(",", ":")).encode()
    return base / ("full-" + hash_bytes(encoded))


def checkpoint(stage):
    """Read the progress marker. The worker verifies both stem hashes before resuming."""
    plain_path(stage, directory=True)
    saved = json.loads(read_stable_bytes(stage / "checkpoint.json", limit=1024))
    _check(isinstance(saved, dict) and saved["stage"] == stage.name
           and isinstance(saved["hashes"], list) and len(saved["hashes"]) == 2
           and type(saved["frames"]) is int and saved["frames"] >= 0)
    return saved


def interrupted_frames(stage, channels):
    """Only offer retry after a failed worker if the journal still matches both prefixes."""
    saved = checkpoint(stage)
    size = len(mdx._header(stage / "0.wav")) + saved["frames"]*channels*4
    for i, expected in enumerate(saved["hashes"], 1):
        path = stage / f"{i}.wav"
        info = plain_path(path)
        _check(info.st_nlink == 1 and size <= info.st_size)
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            left = size
            while left:
                block = stream.read(min(left, 1024*1024))
                _check(bool(block))
                digest.update(block)
                left -= len(block)
        _check(digest.hexdigest() == expected)
    return saved["frames"]


def pending_space(stage, context):
    """Check the decoded source before continuing a private interrupted job."""
    plain_path(stage, directory=True)
    source = stage / "0.wav"
    size = plain_path(source).st_size
    header = mdx._header(source)
    payload = size - len(header)
    stride = context["channels"]*4
    _check(payload > 0 and payload % stride == 0 and context["expected_frames"] in (None, payload//stride))
    with source.open("rb") as f:
        f.seek(len(header))
        _check(hashlib.file_digest(f, "sha256").hexdigest() == context["pcm"])
    completed = 0
    journal = stage / "checkpoint.json"
    if os.path.lexists(journal):
        saved = checkpoint(stage)
        _check(saved["frames"] <= payload//stride)
        for i in (1, 2):
            path = stage / f"{i}.wav"
            stem = plain_path(path)
            if os.path.lexists(stage / "model.json"):
                _check(saved["frames"]*stride == payload and hash_file(path) == saved["hashes"][i-1])
            _check(stem.st_nlink == 1 and len(header)+saved["frames"]*stride <= stem.st_size <= size)
        completed = saved["frames"]*stride
    elif os.path.lexists(stage / "model.json"):
        raise ValueError("Missing completion checkpoint")
    else:
        for i in (1, 2):
            path = stage / f"{i}.wav"
            if os.path.lexists(path):
                _check(plain_path(path).st_nlink == 1)
                _check(header.startswith(read_stable_bytes(path, limit=len(header))))
    return 2*(size-completed), completed//stride


def proofs(folder, report, context, lfe):
    is_tiger=context.get("schema")=="said.full-tiger.v1"
    if is_tiger:
        _check((report["window"],report["hop"],report["overlap"],report["model_rate"])==(529200,176400,3,44100))
    _check(
        report["model"] == ("tiger-dnr" if is_tiger else mdx.MODEL)
        and report["weights"] == (tiger.PINS["tiger-dnr"][2] if is_tiger else mdx.WEIGHT_SHA)
        and report["config"] == (tiger.PINS["tiger-dnr"][1] if is_tiger else mdx.CONFIG_SHA)
        and report["runtime"] == (tiger.RUNTIME if is_tiger else mdx.RUNTIME)
        and report["device"] == (context["device"] if is_tiger else "cpu")
        and report["strategy"] == ("tiger-overlap" if is_tiger else "continuous-hann")
        and report["rate"] == context["rate"]
        and report["channels"] == context["channels"]
        and report["lfe"] == lfe
    )
    frames, rate, channels = report["samples"], context["rate"], context["channels"]
    _check(
        type(frames) is int
        and 0 < frames <= rate * 86400
        and context["expected_frames"] in (None, frames)
    )
    payload = frames * channels * 4
    tracks = [folder / f"{i}.wav" for i in range(3)]
    before = [stamp(plain_path(p)) for p in tracks]
    _check(len({s[:2] for s in before}) == 3)
    header = mdx._header(tracks[0], payload)
    result = {}
    for i, track in enumerate(tracks):
        _check(
            before[i][2] == len(header) + payload
            and mdx._header(track, payload) == header
        )
        digest = hashlib.sha256(header)
        pcm = hashlib.sha256() if i == 0 else None
        with track.open("rb") as f:
            _check(
                stamp(os.fstat(f.fileno()))[:4] == before[i][:4]
                and f.read(len(header)) == header
            )
            for block in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(block)
                if pcm is not None:
                    pcm.update(block)
        if pcm is not None:
            _check(pcm.hexdigest() == context["pcm"])
        result[track.name] = {
            "frames": frames,
            "sample_rate": rate,
            "channels": channels,
            "file_sha256": digest.hexdigest(),
        }
    _check(before == [stamp(plain_path(p)) for p in tracks])
    return result


def read(folder, context, lfe, model_root):
    plain_path(folder, directory=True)
    receipt = folder / "receipt.json"
    model = folder / "model.json"
    before = [stamp(plain_path(p)) for p in (receipt, model)]
    raw = read_stable_bytes(receipt, limit=131072)
    seal = folder / "receipt.sha256"
    plain_path(seal)
    _check(read_stable_bytes(seal, limit=64) == hash_bytes(raw).encode())
    info = json.loads(raw)
    report = json.loads(read_stable_bytes(model, limit=65536))
    request = info["request"]
    _check(
        info["review_required"] is True
        and request["action"] == "separate_full"
        and request["model"] == ("tiger-dnr" if context.get("schema")=="said.full-tiger.v1" else mdx.MODEL)
        and request["identity"] == context
        and info["model"] == report
        and request["stream_index"] == context["index"]
        and request["channel_layout"] == context["layout"]
        and request["window"]
        == {
            "start_sample": 0,
            "end_sample": report["samples"],
            "rate": context["rate"],
            "track_first_pts": context["first_pts"],
            "time_base": context["time_base"],
        }

    )
    if context.get("schema")=="said.full-tiger.v1":
        tiger.inputs(model_root,"tiger-dnr")
    else:
        mdx.verify(model_root)
    _check(info["tracks"] == proofs(folder, report, context, lfe))
    _check(before == [stamp(plain_path(p)) for p in (receipt, model)])
    return report["samples"]
