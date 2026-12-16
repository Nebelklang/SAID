"""SAID Sound Studio adapter for the episode workflow's local MDX23C engine."""

import hashlib
import json
import os
import struct
import sys
from pathlib import Path

MODEL = "mdx23c"
WEIGHTS = "MDX23C-8KFFT-InstVoc_HQ.ckpt"
CONFIG = "model_2_stem_full_band_8k.yaml"
WEIGHT_SHA = "49d51472769e34a2501cd1da782346a3212555c3a5619fc2c53507445528d816"
CONFIG_SHA = "451765e869b78dcb9ca9188a74da31f581b7254ff0e8b532aa76b974148de947"
RUNTIME = "audio-separator-0.47.0"
RATE = 44100


def installed(python, root):
    return bool(python and root and python.is_file() and (root / WEIGHTS).stat().st_size == 448101203
                and (root / CONFIG).stat().st_size == 709)


def verify(root):
    for name, expected in ((CONFIG, CONFIG_SHA), (WEIGHTS, WEIGHT_SHA)):
        with (root / name).open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                raise ValueError("Changed MDX model component")


def _offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise PermissionError("Local MDX processing only")


# Same model grid as the native MDXC demixer, independent of file I/O boundaries.
OVERLAP = 8
WINDOW = (256 - 1) * 1024
HOP = WINDOW // OVERLAP


def _overlap(chunks, channels, infer, *, skip_before=0):
    """Emit each hop once after all overlapping estimates are available."""
    import numpy as np

    size,overlap=getattr(infer,"grid",(WINDOW,OVERLAP))
    hop_size=size//overlap
    # Periodic Hann translates sum to overlap/2. Keep that sum at both ends too.
    weight = (2 / overlap * np.sin(np.pi * np.arange(size) / size)**2)[:, None]
    if getattr(infer,"rectangular",False):
        weight.fill(1/overlap)
    window = np.zeros((size, channels), dtype=np.float32)
    total = np.zeros_like(window, dtype=np.float64)
    pending = np.empty((0, channels), dtype=np.float32)
    skip = overlap - 1
    remaining = 0

    window_end = 0

    def advance(hop):
        nonlocal skip, remaining, window_end
        window_end += hop_size
        window[:-hop_size] = window[hop_size:]
        window[-hop_size:] = hop
        total[:-hop_size] = total[hop_size:]
        total[-hop_size:] = 0
        if window_end > skip_before and np.any(window):
            prediction = infer(window)
            if prediction.shape != window.shape or not np.isfinite(prediction).all():
                raise ValueError("Invalid MDX window")
            total[:] += prediction * weight
        if skip:
            skip -= 1
        else:
            count = min(hop_size, remaining)
            if count:
                remaining -= count
                yield total[:count].astype("float32")

    for chunk in chunks:
        remaining += len(chunk)
        data = np.concatenate((pending, chunk))
        stop = len(data) // hop_size * hop_size
        for start in range(0, stop, hop_size):
            yield from advance(data[start:start + hop_size])
        pending = data[stop:].copy()
    tail = np.zeros((hop_size, channels), dtype=np.float32)
    if len(pending):
        tail[:len(pending)] = pending
        yield from advance(tail)
        tail.fill(0)
    for _ in range(overlap - 1):
        yield from advance(tail)
    if remaining:
        raise ValueError("MDX tail was not flushed")


def _continuous(source, infer, block=65536, *, resume=0):
    """Streaming sample-rate conversion in both directions. Never round per block."""
    import numpy as np
    import soxr

    rate, channels = source.samplerate, source.channels
    forward = soxr.ResampleStream(rate, RATE, channels)
    reverse = soxr.ResampleStream(RATE, rate, channels)

    def inputs():
        while source.tell() < len(source):
            x = source.read(block, dtype="float32", always_2d=True)
            if not len(x) or not np.isfinite(x).all():
                raise ValueError("Invalid audio data")
            yield forward.resample_chunk(x, last=source.tell() == len(source))

    remaining = len(source)
    # Replay both resamplers on the original grid, omitting only model calls
    # whose last contribution precedes the filter warm-up and overlap check.
    before = max(0, (resume - 2*rate)*RATE//rate)
    for piece in _overlap(inputs(), channels, infer, skip_before=before):
        values = reverse.resample_chunk(piece)[:remaining]
        remaining -= len(values)
        if len(values):
            yield values
    # Flush the FIR delay. A few guard samples cover fractional end rounding.
    tail = reverse.resample_chunk(np.zeros((16, channels), dtype="float32"), last=True)
    if remaining > len(tail):
        raise ValueError("Incomplete resampler output")
    if remaining:
        yield tail[:remaining]


def _header(path, payload=None):
    """Preserve FFmpeg's float RIFF/RF64 header including the original speaker mask."""
    with path.open("rb") as file:
        prefix = file.read(65536)
    if payload is None:
        offset = 12
        while offset+8 <= len(prefix) and prefix[offset:offset+4] != b"data":
            length = int.from_bytes(prefix[offset+4:offset+8], "little")
            offset += 8 + length + (length & 1)
        payload = path.stat().st_size - offset - 8
    start = path.stat().st_size - payload
    if not (prefix[:4] in (b"RIFF", b"RF64") and prefix[8:12] == b"WAVE"
            and 44 <= start <= len(prefix) and prefix[start-8:start-4] == b"data"):
        raise ValueError("Unsupported decoded WAV layout")
    # FFmpeg's float PCM output uses one data chunk and no trailing chunks.
    size = path.stat().st_size
    data_bytes = int.from_bytes(prefix[start-4:start], "little")
    riff_bytes = int.from_bytes(prefix[4:8], "little")
    if prefix[:4] == b"RF64":
        if (prefix[12:16] != b"ds64" or len(prefix) < 48 or data_bytes != 0xffffffff
                or riff_bytes != 0xffffffff):
            raise ValueError("Invalid RF64 header")
        length, total, audio, frames, table = struct.unpack_from("<IQQQI", prefix, 16)
        if length != 28 or table or total != size-8 or audio != payload:
            raise ValueError("RF64 length mismatch")
    elif data_bytes != payload or riff_bytes != size-8:
        raise ValueError("RIFF length mismatch")
    offset = 12
    while offset < start-8:
        tag, length = struct.unpack_from("<4sI", prefix, offset)
        if tag == b"fmt ":
            if length < 16 or offset+8+length > start-8:
                raise ValueError("Invalid PCM format")
            align = int.from_bytes(prefix[offset+20:offset+22], "little")
            if not align or payload % align or (prefix[:4] == b"RF64" and frames != payload // align):
                raise ValueError("PCM frame count mismatch")
            break
        offset += 8 + length + (length & 1)
    else:
        raise ValueError("Missing PCM format")
    return prefix[:start]


def _checkpoint(stage, outputs, digests, frames):
    import uuid

    for stream in outputs:
        stream.flush()
        os.fsync(stream.fileno())
    record = dict(stage=stage.name, frames=frames, hashes=[h.hexdigest() for h in digests])
    temp = stage / ("checkpoint-" + uuid.uuid4().hex)
    with temp.open("x", encoding="ascii") as f:
        json.dump(record, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, stage / "checkpoint.json")


def _write_full(stage, source, reference, header, infer):
    import numpy as np
    import stat
    from contextlib import ExitStack

    frames, rate, stride = len(source), source.samplerate, source.channels*4
    journal = stage / "checkpoint.json"
    resume = 0
    restarting = journal.exists()
    if restarting:
        if journal.stat().st_size > 1024:
            raise ValueError("Invalid MDX checkpoint")
        record = json.loads(journal.read_bytes())
        resume = record["frames"]
        if record["stage"] != stage.name or type(resume) is not int or not 0 <= resume <= frames:
            raise ValueError("Wrong MDX checkpoint")
    digests = [hashlib.sha256(), hashlib.sha256()]
    with ExitStack() as stack:
        outputs = []
        for index, digest in enumerate(digests, 1):
            path = stage / f"{index}.wav"
            if not restarting and not os.path.lexists(path):
                stream = stack.enter_context(path.open("x+b"))
            else:
                before = path.lstat()
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or path.is_symlink():
                    raise ValueError("Invalid partial stem")
                stream = stack.enter_context(path.open("r+b"))
                if not os.path.samestat(before, os.fstat(stream.fileno())) or before.st_size > len(header)+frames*stride:
                    raise ValueError("Changed partial stem")
            if not restarting:
                # A crash while creating the initial pair can leave one or two
                # header prefixes. No samples are valid before the first journal.
                if not header.startswith(stream.read(len(header) + 1)):
                    raise ValueError("Unverified partial stem")
            else:
                left = len(header)+resume*stride
                while left:
                    block = stream.read(min(left, 1024*1024))
                    if not block:
                        raise ValueError("Incomplete partial stem")
                    digest.update(block)
                    left -= len(block)
                if digest.hexdigest() != record["hashes"][index-1]:
                    raise ValueError("Changed partial stem")
                stream.seek(len(header)+max(0, resume-rate//2)*stride)
            outputs.append(stream)
        if not restarting:
            for stream, digest in zip(outputs, digests):
                stream.write(header[stream.tell():])
                digest.update(header)
            _checkpoint(stage, outputs, digests, 0)
        if resume:
            print("SAID_MDX_FRAMES", resume, frames, flush=True)
        if resume == frames:
            return resume
        saved = position = 0
        check = max(0, resume-rate//2)
        reference.seek(check)
        for estimate in _continuous(source, infer, resume=resume):
            start = position
            position += len(estimate)
            if position <= check:
                continue
            estimate = estimate[max(0, check-start):]
            x = reference.read(len(estimate), dtype="float32", always_2d=True)
            if x.shape != estimate.shape or not np.isfinite(estimate).all() or np.max(np.abs(estimate)) > 8:
                raise ValueError("Invalid full-track estimate")
            overlap = max(0, min(position, resume)-max(start, check))*stride
            blocks = [samples.astype("<f4", copy=False).tobytes() for samples in (estimate, x-estimate)]
            if overlap and any(f.read(overlap) != b[:overlap] for f, b in zip(outputs, blocks)):
                raise ValueError("MDX restart boundary differs")
            if position <= resume:
                continue
            for stream, digest, block in zip(outputs, digests, blocks):
                stream.write(block[overlap:])
                digest.update(block[overlap:])
            if not saved or position-saved >= 8*rate or position == frames:
                _checkpoint(stage, outputs, digests, position)
                saved = position
            print("SAID_MDX_FRAMES", position, frames, flush=True)
        if reference.tell() != frames or position != frames:
            raise ValueError("Incomplete full-track output")
        return resume


def full_track(stage, engine, lfe):
    import numpy as np
    import soundfile as sf
    import torch

    original = stage / "0.wav"
    with sf.SoundFile(original) as source, sf.SoundFile(original) as reference:
        channels, rate, frames = source.channels, source.samplerate, len(source)
        if not (1 <= channels <= 8 and 8000 <= rate <= 96000 and 0 < frames <= rate * 86400
                and source.subtype == "FLOAT" and lfe in (-1, 3) and lfe < channels):
            raise ValueError("Unsupported full-track PCM")
        header = _header(original, frames * channels * 4)

        def infer(window):
            result = np.zeros_like(window)
            # Preserve the stereo image. For surround, never mix one channel into another.
            for channel in range(1 if channels == 2 else channels):
                if channel == lfe:
                    continue
                pair = window if channels == 2 else np.repeat(window[:, channel:channel+1], 2, axis=1)
                if not np.any(pair):
                    continue
                tensor = torch.from_numpy(np.ascontiguousarray(pair.T))[None]
                estimates = engine.model_run(tensor)
                vocals = estimates[0, 0].cpu().numpy().T
                if vocals.shape != (WINDOW, 2):
                    raise ValueError("Unexpected MDX tensor")
                if channels == 2:
                    result[:] = vocals
                else:
                    result[:, channel] = vocals.mean(axis=1)
            return result

        with torch.inference_mode():
            resumed = _write_full(stage, source, reference, header, infer)
    return {"model": MODEL, "weights": WEIGHT_SHA, "config": CONFIG_SHA, "runtime": RUNTIME,
            "model_rate": RATE, "device": "cpu", "samples": frames, "channels": channels, "rate": rate,
            "strategy": "continuous-hann", "window": WINDOW, "hop": HOP, "overlap": OVERLAP,
            "lfe": lfe, "header_bytes": len(header), "resumed_frames": resumed}


def run(root, stage, *, full_lfe=None):
    if os.environ.get("CUDA_VISIBLE_DEVICES") != "-1":
        raise RuntimeError("CPU only")
    sys.addaudithook(_offline)
    verify(root)
    os.environ["AUDIO_SEPARATOR_MODEL_DIR"] = str(root)
    from importlib.metadata import version

    if "audio-separator-" + version("audio-separator") != RUNTIME:
        raise RuntimeError("Unexpected separator runtime")

    import numpy as np
    import soundfile as sf
    import torch
    from audio_separator.separator import Separator
    from scipy.signal import resample_poly

    class LocalSeparator(Separator):
        def setup_accelerated_inferencing_device(self):
            # The pinned MDXC checkpoint uses PyTorch only. Avoid the optional ONNX GPU preload.
            self.torch_device = self.torch_device_cpu = torch.device("cpu")
            self.onnx_execution_provider = ["CPUExecutionProvider"]

        def download_model_files(self, model_filename):
            if model_filename != WEIGHTS:
                raise ValueError("Unknown checkpoint")
            return WEIGHTS, "MDXC", "MDX23C InstVoc HQ", str(root / WEIGHTS), str(root / CONFIG)

        def download_file_if_not_exists(self, url, output_path):
            raise RuntimeError("No downloads in Sound Studio")

    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    if full_lfe is None:
        source, rate = sf.read(stage / "0.wav", dtype="float32", always_2d=True)
        if not (8000 <= rate <= 96000 and 0 < len(source) <= 30 * rate and source.shape[1] in (1, 2)
                and np.isfinite(source).all()):
            raise ValueError("Invalid source")
    separator = LocalSeparator(model_file_dir=str(root), output_dir=str(stage), output_format="WAV",
                               mdxc_params={"segment_size": 256, "override_model_segment_size": False,
                                            "batch_size": 1, "overlap": 8, "pitch_shift": 0})
    if separator.torch_device.type != "cpu":
        raise RuntimeError("Expected CPU inference")
    separator.load_model(model_filename=WEIGHTS)
    engine = separator.model_instance
    if engine.torch_device.type != "cpu" or next(engine.model_run.parameters()).device.type != "cpu":
        raise RuntimeError("Expected CPU weights")
    if full_lfe is not None:
        if list(engine.model_data_cfgdict.training.instruments) != ["Vocals", "Instrumental"]:
            raise ValueError("Unexpected MDX stem order")
        report = full_track(stage, engine, full_lfe)
        import uuid
        temp = stage / ("report-" + uuid.uuid4().hex)
        with temp.open("x", encoding="utf-8") as file:
            json.dump(report, file, allow_nan=False)
        os.replace(temp, stage / "model.json")
        return
    mix = resample_poly(source, RATE, rate, axis=0)
    if source.shape[1] == 1:
        mix = np.repeat(mix, 2, axis=1)
    # Use the same MDXC demixer before the file exporter's per-stem peak normalization.
    def completed(module, inputs, output):
        print("SAID_MDX_BATCH", flush=True)

    hook = engine.model_run.register_forward_hook(completed)
    try:
        with torch.inference_mode():
            voice = engine.demix(np.ascontiguousarray(mix.T))["Vocals"].T
    finally:
        hook.remove()
    if voice.shape != mix.shape:
        raise ValueError("Unexpected MDX output grid")
    if source.shape[1] == 1:
        voice = voice.mean(axis=1, keepdims=True)
    voice = resample_poly(voice, rate, RATE, axis=0)[:len(source)]
    if voice.shape != source.shape or not np.isfinite(voice).all() or np.abs(voice).max() > 8:
        raise ValueError("Invalid voice estimate")
    # Keep the original clock and the entire residual, including any resampling loss.
    for index, samples in enumerate((voice, source - voice), 1):
        with (stage / f"{index}.wav").open("xb") as file:
            sf.write(file, samples, rate, format="WAV", subtype="FLOAT")
    report = {"model": MODEL, "weights": WEIGHT_SHA, "config": CONFIG_SHA, "runtime": RUNTIME, "model_rate": RATE,
                  "device": "cpu", "samples": len(source), "channels": source.shape[1], "rate": rate,
                  "strategy": "mdx23c-voice-and-complement", "overlap": 8, "segment_size": 256}
    with (stage / "model.json").open("x", encoding="utf-8") as file:
        json.dump(report, file, allow_nan=False)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]), full_lfe=int(sys.argv[3]) if len(sys.argv) == 4 else None)
