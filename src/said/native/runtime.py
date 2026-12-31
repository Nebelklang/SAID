"""Build the bundled speech engine on demand and render bounded, local voice previews."""
import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
import time
import wave

from ..core.jobs import project_lock, write_receipt
from ..core.model_readiness import Artifact, DRAMA_VARIANTS, _identity
from ..core.packs import store_path
from ..core.provenance import hash_file

from .sources import SOURCE, materialize

SPEC = SOURCE / "model_specs/fish_drama3.json"
_BINARY = "audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli"


def identify(model, *, _verified=None):
    """Match by content. A custom file name and an installed file name are equivalent."""
    before = _identity(model)
    size = before[2]
    def fingerprint():
        if _verified is not None and _verified[:2] == (model, before):
            return _verified[2]
        return hash_file(model)
    choices = [(key, item) for key, item in DRAMA_VARIANTS.items() if item.size == size]
    if not choices:
        from .gguf import layout
        engine = layout(model)
        digest = fingerprint()
        if _identity(model) != before:
            raise ValueError("drama_model_pin_mismatch")
        return "local-" + engine, Artifact(model.name, size, digest, "")
    digest = fingerprint()
    key, item = next(((k, v) for k, v in choices if v.sha256 == digest), (None, None))
    if item is None or _identity(model) != before:
        raise ValueError("drama_model_pin_mismatch")
    return key, item


def revision(backend):
    if backend not in ("cpu", "cuda", "metal", "vulkan", "hip"):
        raise ValueError("unsupported_backend")
    digest = hashlib.sha256(f"{platform.system()}:{platform.machine()}:{backend}:1".encode())
    for path in sorted(SOURCE.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(SOURCE).as_posix().encode() + b"\0")
            digest.update(bytes.fromhex(hash_file(path)))
    return digest.hexdigest()


def ensure_runtime(root, backend="cpu"):
    """Build only from the installed source. Never discover an executable on a model path."""
    stamp = revision(backend)
    build = root / stamp[:20]
    receipt = build / "runtime.json"
    executable = build / "bin" / _BINARY
    with project_lock(build, "native-build", write_status=False):
        if receipt.exists():
            row = json.loads(receipt.read_text(encoding="utf-8"))
            if (row.get("source") != stamp or executable.is_symlink()
                    or hash_file(executable) != row.get("executable")):
                raise RuntimeError("native_runtime_changed")
            return executable
        cmake = shutil.which("cmake")
        if not cmake:
            raise RuntimeError("cmake_required")
        source = build / "source"
        materialize(root, source)
        flags = [f"-DENGINE_ENABLE_{kind.upper()}={'ON' if backend == kind else 'OFF'}"
                 for kind in ("cuda", "hip", "metal", "vulkan")]
        # Respect a lower build budget on machines shared with other work.
        budget = os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL", "")
        jobs = budget if budget in ("1","2","3") else "4"
        with (build / "build.log").open("wb") as log:
            for cmd in ([cmake, "-S", str(source), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release",
                         "-DSPM_ENABLE_SHARED=OFF", "-DAUDIOCPP_DEPLOYMENT_BUILD=OFF", "-DENGINE_ENABLE_LLAMAFILE=OFF",
                         "-DCMAKE_RUNTIME_OUTPUT_DIRECTORY_RELEASE=" + str(build / "bin"), *flags],
                        [cmake, "--build", str(build), "--target", "audiocpp_cli", "--config", "Release",
                         "--parallel", jobs]):
                if subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode:
                    raise RuntimeError("native_build_failed")
        if revision(backend) != stamp:
            raise RuntimeError("native_source_changed")
        write_receipt(receipt, {"source": stamp, "executable": hash_file(executable)})
    return executable


def compile_line(text, seconds, *, direction=""):
    """Keep direction separate. A frame budget is a ceiling, never a timing approval."""
    if (not isinstance(text, str) or not text.strip() or len(text) > 400
            or any(c in text for c in "\0<>[]") or text.lstrip().startswith("-")):
        raise ValueError("invalid_spoken_text")
    if type(seconds) not in (int, float) or not 0.05 <= seconds <= 30:
        raise ValueError("invalid_duration")
    return {"spoken": text.strip(), "direction": direction, "frames": int(seconds * 44100 / 2048)}


def _vulkan_device(exe):
    # Ask the very same binary, so indices respect the driver's visibility mask.
    result = subprocess.run([str(exe),"--list-devices"], cwd=SOURCE, capture_output=True, timeout=30)
    devices = re.findall(rb'^Vulkan:(\d+) ".*" \[(I?GPU)\]\r?$', result.stdout, re.M)
    if result.returncode or not devices:
        raise RuntimeError("vulkan_unavailable")
    return min(devices, key=lambda row: row[1]!=b"GPU")[0].decode("ascii")


def speech_end(raw, rate):
    """Keep 100 ms beyond the last peak above -60 dBFS. Ignore short gaps."""
    import numpy as np
    x = np.frombuffer(raw, "<i2")
    active = np.flatnonzero((x > 32) | (x < -32))
    if not len(active) or active[-1] < rate * .25 or len(x)-active[-1] < rate*.22:
        return len(x)
    return int(active[-1])+1+rate//10


DELIVERY_STYLES = {
    "joy": "with bright eager excitement",
    "sad": "with heavy, deflated sadness",
    "fear": "breathless and terrified",
    "anger": "furious, barely holding it together",
}
DIRECTIONS = ("auto","neutral","whisper","emphasis",*DELIVERY_STYLES)


def scene_direction(reference, spoken):
    """Estimate a breathy ending only from an explicitly paired original line."""
    if not reference or not reference.get("scene"):
        return spoken, {}
    raw = base64.b64decode(reference["pcm"], validate=True)
    plan = {"window_ms": reference.get("window_ms",round(len(raw)/32)), "delivery": "unmeasured"}
    # A delivery override changes acting, not the available speech window.
    try:
        end = speech_end(raw,16000)
    except ImportError:
        end = len(raw)//2
    if end*2 < len(raw):
        plan["slot_ms"] = plan["window_ms"]
        plan["window_ms"] = min(plan["window_ms"],round(end/16))
    mode = reference.get("direction","auto")
    if mode in DELIVERY_STYLES:
        return f"[{DELIVERY_STYLES[mode]}] {spoken}", {**plan, "delivery":mode}
    if mode == "emphasis":
        return "<emphasis>"+spoken+"</emphasis>", {**plan, "delivery":mode}
    if mode == "neutral":
        return spoken, {**plan, "delivery":"neutral"}
    if reference.get("direction") == "whisper":
        return "<whisper>"+spoken+"</whisper>", {**plan, "delivery":"whisper"}
    try:
        import numpy as np
        import parselmouth
        from .prosody_transfer import tracks
        track = tracks(np.frombuffer(raw, "<i2", count=end) / 32768.,16000,parselmouth)
    except (ImportError, ValueError, RuntimeError):
        return spoken, plan
    voiced = np.isfinite(track["st"])
    n = len(voiced)
    tail = min(60, n//4)
    plan["delivery"] = "neutral"
    if (tail >= 35 and voiced[:n//2].mean() > .55 and voiced[-tail:].mean() < .08
            and track["active"][-tail:].mean() > .8 and
            np.median(track["level"][-tail:]) > -14):
        words = list(re.finditer(r"[^\W\d_]+", spoken))
        if len(words) >= 3 and " " in spoken:
            start = words[-1].start()
            from .meaning_anchors import ending_pair
            anchor = reference.get("anchor")
            if not anchor:
                anchor = ending_pair(reference.get("words",""), spoken)
                if anchor:
                    plan["automatic_anchor"] = anchor
            if anchor:
                matches = []
                for phrase, line_text in zip(anchor, (reference["words"], spoken)):
                    hits = list(re.finditer(r"(?<!\w)"+re.escape(phrase.strip())+r"(?!\w)", line_text, re.I))
                    if len(hits)!=1 or any(c.isalnum() for c in line_text[hits[0].end():]):
                        return spoken, {**plan, "delivery":"ambiguous"}
                    matches.append(hits[0])
                start = matches[1].start()
                plan["anchor_used"] = True
            plan["delivery"] = "possible_whisper"
            spoken = spoken[:start] + "<whisper>" + spoken[start:] + "</whisper>"
    return spoken, plan


# Lexical tone or pitch accent can encode word identity in the source.
_LEXICAL_PITCH_SOURCES = {"zh", "cmn", "yue", "th", "vi", "ja", "sv"}


def guide_delivery(reference, pcm, rate, output, plan):
    """Keep the original candidate unless pitch and energy agree at least as well."""
    if (plan and reference.get("target_locale") == "de"
            and reference.get("source_locale", "").lower().split("-")[0] in _LEXICAL_PITCH_SOURCES):
        plan["contour"] = "lexical_pitch"
        plan.pop("delivery_distance", None)
        return
    if not plan or plan["delivery"] == "unmeasured":
        return
    plan["contour"] = "unchanged"
    seconds = len(pcm)/(2*rate)
    duration = len(base64.b64decode(reference["pcm"]))/32000
    if not .75 <= seconds/duration <= 1.25:
        plan["contour"] = "timing"
        return
    try:
        import numpy as np
        import parselmouth
        from . import prosody_transfer as pt
    except ImportError:
        plan["contour"] = "unavailable"
        return
    raw = base64.b64decode(reference["pcm"], validate=True)
    src = np.frombuffer(raw, "<i2")/32768.
    dry = np.frombuffer(pcm, "<i2")/32768.
    groups = [(0., seconds)], [(0., duration)]
    try:
        original = pt.tracks(src, 16000, parselmouth)
        donor = pt.tracks(dry, rate, parselmouth)
        before = pt.contour_distance(donor, original, *groups)
        curve = pt.contour_plan(donor, original, *groups, strength=.4)
        wet = pt.apply_contour(dry, rate, curve, parselmouth)
        if len(wet) != len(dry) or not np.isfinite(wet).all():
            return
        after = pt.contour_distance(pt.tracks(wet, rate, parselmouth), original, *groups)
    except (ValueError, RuntimeError):
        return
    if all(v is not None and np.isfinite(v) for v in before.values()):
        plan["delivery_distance"] = before
    if any(before[k] is None or after[k] is None or after[k] > before[k] for k in before):
        return
    if after == before:
        return
    plan["delivery_distance"] = after
    plan["contour"] = "line"
    plan["dry_audio"] = base64.b64encode(output.read_bytes()).decode("ascii")
    with wave.open(str(output), "wb") as stream:
        stream.setparams((1,2,rate,0,"NONE","NONE"))
        stream.writeframes(np.rint(wet*32767).astype("<i2").tobytes())


def _reference_pcm(reference):
    if not isinstance(reference, dict) or set(reference)-{"scene","anchor","window_ms","target_locale","direction","source_locale"} != {"pcm", "words"} or type(reference.get("scene",False)) is not bool:
        raise ValueError("invalid_reference")
    if reference.get("direction","auto") not in DIRECTIONS:
        raise ValueError("invalid_reference")
    if "source_locale" in reference and (
            not reference.get("scene") or not isinstance(reference["source_locale"], str)
            or not re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8}){0,3}", reference["source_locale"])):
        raise ValueError("invalid_reference")
    if "target_locale" in reference and reference["target_locale"]!="de":
        raise ValueError("invalid_reference")
    if "window_ms" in reference and (type(reference["window_ms"]) is not int or
            not 50 <= reference["window_ms"] <= 30000):
        raise ValueError("invalid_reference")
    anchor = reference.get("anchor")
    if anchor is not None and (not isinstance(anchor,list) or len(anchor)!=2 or
            not all(isinstance(s,str) and 0<len(s.strip())<=100 for s in anchor)):
        raise ValueError("invalid_reference")
    words, pcm = reference["words"], reference["pcm"]
    if (not isinstance(words, str) or not words.strip() or len(words)>400
            or words.lstrip().startswith("-") or any(c in words for c in "\0<>[]")
            or not isinstance(pcm, str) or len(pcm)>(640000 if reference.get("scene") else 220000)):
        raise ValueError("invalid_reference")
    try:
        raw = base64.b64decode(pcm, validate=True)
    except ValueError as exc:
        raise ValueError("invalid_reference") from exc
    if not 32000 <= len(raw) <= (480000 if reference.get("scene") else 160000) or len(raw)%2 or not any(raw):
        raise ValueError("invalid_reference")
    return raw


def reference_args(reference, work):
    if reference is None:
        return []
    # The scene drives timing and delivery. Only the voice prompt follows the role.
    if isinstance(reference,dict) and "voice_prompt" in reference:
        scene = reference.copy()
        reference = scene.pop("voice_prompt")
        _reference_pcm(scene)
        if not scene.get("scene"):
            raise ValueError("invalid_reference")
    raw = _reference_pcm(reference)
    words = reference["words"]
    path = Path(work)/"reference.wav"
    with wave.open(str(path),"wb") as stream:
        stream.setparams((1,2,16000,0,"NONE","NONE"))
        stream.writeframes(raw)
    return ["--voice-ref", str(path), "--reference-text", words.strip()]


def render_selected(setup, text, *, backend="cpu", reference=None):
    """Snapshot the explicit selection, never fall back to a previously configured variant."""
    verified = None
    with setup.lock:
        candidate = setup.benchmark_target()
        provider = setup.provider
        if candidate:
            model, digest, variant = candidate
            if variant == "local":
                job, stamps = setup.checked_files.get("drama3", (None, ()))
                if job is setup.drama_install and len(stamps) == 1 and stamps[0][0] == model:
                    verified = (model, stamps[0][1], digest)
            provider = None
        elif setup.drama_install["state"] == "idle":
            model = getattr(provider, "checked_model", lambda: None)()
            digest = provider.artifact.sha256 if model else None
        else:
            model = None
    if not model:
        raise ValueError("model_not_ready")
    variation = 0
    if isinstance(reference,dict) and "take_variant" in reference:
        reference = reference.copy()
        variation = reference.pop("take_variant")
        if type(variation) is not int or not 1 <= variation <= 2_000_000:
            raise ValueError("invalid_reference")
    def attempt(seed):
        duration = 8
        if isinstance(reference,dict) and reference.get("scene") and isinstance(reference.get("pcm"),str):
            duration = min(30, max(8, len(reference["pcm"])*.75/32000*1.35))
        return render(model, text, backend=backend, seconds=duration, provider=provider, expected_sha256=digest,
                      _verified=verified, reference=reference, seed=seed+1024*variation)
    first = attempt(123)
    if not reference or first.get("attempts") or not first.get("window_ms"):
        return first
    pool = [first]
    if first["reached_limit"] or abs(first["samples"]/first["rate"] - first["window_ms"]/1000) > .08:
        pool.append(attempt(347))
    return select_scene(pool, reference)


def ending_distance(path):
    import parselmouth
    import numpy as np
    from .prosody_transfer import tracks
    audio = parselmouth.Sound(str(path))
    try:
        measured = tracks(audio.values[0],audio.sampling_frequency,parselmouth)
    except (ValueError,RuntimeError):
        return 1.
    active = np.flatnonzero(measured["active"])[-50:]
    if len(active)<25:
        return 1.
    return whisper_penalty(measured, active)


def whisper_penalty(measured, active):
    """Distinguish a sustained unvoiced ending from a short breath followed by silence."""
    import numpy as np
    voicing = float(np.mean(np.isfinite(measured["st"][active])))
    # Original detection requires >80% activity. Allow a 100 ms natural release.
    tail = measured["active"][-60:]
    lost = max(0., .80 - float(np.mean(tail)))
    return min(1., voicing + lost)


def _quiet_gaps(samples, rate, *, prominent=False):
    """Interior gaps in 10 ms frames. Keep the renderer's original peak threshold."""
    import numpy as np
    size = rate//100
    levels = np.max(np.abs(samples[:len(samples)//size*size].reshape(-1,size).astype(float)),axis=1)
    for a,b in np.flatnonzero(np.diff(np.r_[0,levels<=100,0])).reshape(-1,2):
        if a==0 or b==len(levels):
            continue
        if prominent and (b-a<30 or a<20 or b+20>len(levels)
                          or levels[a-20:a].max()<1000 or levels[b:b+20].max()<1000):
            continue
        yield int(a),int(b)


def pause_shift(original, rendered):
    """Report the largest clear internal pause shift without altering audio."""
    try:
        import io
        import numpy as np
        def pauses(raw):
            with wave.open(io.BytesIO(raw)) as stream:
                rate = stream.getframerate()
                if stream.getparams()[:2]!=(1,2) or rate<8000:
                    return []
                samples = np.frombuffer(stream.readframes(stream.getnframes()),"<i2")
            return list(_quiet_gaps(samples,rate,prominent=True))
        before,after = pauses(original),pauses(rendered)
    except (ImportError,EOFError,wave.Error,ValueError):
        return None
    if not before or len(before)!=len(after):
        return None
    def distance(pair):
        (a,b),(c,d) = pair
        return max(abs(a-c),abs(b-d))
    pair = max(zip(before,after),key=distance)
    if distance(pair)>15:
        return {key:[a*10,b*10] for key,(a,b) in zip(("original","take"),pair)}
    return None


def fit_dialogue_pause(raw, reference, tempo=1.0):
    """Fit one contained gap in an unmarked quick take, keeping both outer edges."""
    import io
    if not 1 <= tempo < 1.12:
        return raw
    try:
        import numpy as np
        import parselmouth
        with wave.open(io.BytesIO(raw)) as stream:
            if stream.getparams()[:3] != (1, 2, 44100):
                return raw
            x = np.frombuffer(stream.readframes(stream.getnframes()), "<i2")
            if len(x) != stream.getnframes() or len(x) < 44100:
                return raw
        source = np.frombuffer(base64.b64decode(reference["pcm"], validate=True), "<i2")
        def gap(samples, rate):
            gaps = list(_quiet_gaps(samples, rate, prominent=True))
            return gaps[0] if len(gaps) == 1 else None
        original, rendered = gap(source, 16000), gap(x, 44100)
        if not original or not rendered:
            return raw
        a, b = original
        c, d = rendered
        if a > c or b < d or max(c-a, b-d) <= 15 or min(a, len(x)/441-b) < 30:
            return raw
        # Keep 50 ms of room tone beside each phrase. Crossfade at the fixed edges.
        edge, fade = 4410, 882
        weight = np.linspace(0, 1, fade)
        def shorten(y, delta, first):
            if not delta:
                return y
            body = y[edge:] if first else y[:-edge]
            n = max(len(body)-delta*441, int(np.ceil(len(body)*tempo/1.12)))
            sound = parselmouth.Sound(body.astype(float)/32768, 44100)
            wet = sound.lengthen(minimum_pitch=70, maximum_pitch=500, factor=n/len(body)).values[0]
            if abs(len(wet)-n)>2 or len(wet)*1.12<len(body)*tempo or not np.isfinite(wet).all() or np.max(np.abs(wet))>=1:
                raise ValueError("unsafe fit")
            z = np.rint(wet*32768).clip(-32768,32767).astype("<i2")
            def join(left, right):
                return np.rint(left*(1-weight)+right*weight).astype("<i2")
            if first:
                return np.concatenate([y[:edge], join(body[:fade], z[:fade]), z[fade:]])
            return np.concatenate([z[:-fade], join(z[-fade:], body[-fade:]), y[-edge:]])
        left = shorten(x[:(c+5)*441], c-a, True)
        right = shorten(x[(d-5)*441:], b-d, False)
        if max(abs(int(left[-1])), abs(int(right[0])))>100:
            return raw
        wet = np.concatenate([left, np.zeros(len(x)-len(left)-len(right), dtype="<i2"), right])
        fitted = gap(wet, 44100)
        if not fitted:
            return raw
        u, v = fitted
        if abs(u-a)>c-a or abs(v-b)>b-d or max(abs(u-a),abs(v-b))>15 or v-u<=d-c:
            return raw
        out = io.BytesIO()
        with wave.open(out, "wb") as stream:
            stream.setparams((1,2,44100,0,"NONE","NONE"))
            stream.writeframes(wet.tobytes())
        return out.getvalue()
    except (ImportError, EOFError, wave.Error, RuntimeError, ValueError, OSError):
        return raw


def _fit_quiet(row, reference):
    """Remove only excess stillness. Preserve the dry render for later edits."""
    import io
    if row["reached_limit"] or not row.get("audio"):
        return row
    try:
        import numpy as np
    except ImportError:
        return row
    rate = row["rate"]
    target = round(row["window_ms"]*rate/1000)
    if row["samples"]<=target:
        return row
    with wave.open(io.BytesIO(base64.b64decode(row["audio"]))) as stream:
        raw = stream.readframes(row["samples"])
    x = np.frombuffer(raw,"<i2")
    end = max(target,speech_end(raw,rate))
    x = x[:end]
    # Keep pauses as long as those in the original, including breaths.
    source = np.frombuffer(base64.b64decode(reference["pcm"]),"<i2")
    keep = max([12]+[b-a for a,b in _quiet_gaps(source,16000)])
    for a,b in reversed(list(_quiet_gaps(x,rate))):
        remove = min(len(x)-target,(b-a-keep)*(rate//100))
        if remove<=0:
            continue
        mid = ((a+b)*(rate//100)-remove)//2
        fade = rate//200
        weight = np.linspace(0,1,fade)
        mix = x[mid:mid+fade]*(1-weight)+x[mid+remove:mid+remove+fade]*weight
        x = np.concatenate((x[:mid],np.rint(mix).astype("<i2"),x[mid+remove+fade:]))
    if len(x)==row["samples"]:
        return row
    out = io.BytesIO()
    with wave.open(out,"wb") as stream:
        stream.setparams((1,2,rate,0,"NONE","NONE"))
        stream.writeframes(x.tobytes())
    return dict(row,dry_audio=row["audio"],samples=len(x),quiet_removed=row["samples"]-len(x),
                audio=base64.b64encode(out.getvalue()).decode("ascii"))


def select_scene(pool, reference=None):
    import io
    if reference and reference.get("pcm"):
        pool = [_fit_quiet(row,reference) for row in pool]
    # Compare like-for-like measurements only. Never reward missing pitch data.
    comparable = all(row.get("delivery_distance") for row in pool)
    def score(row):
        ratio = row["samples"]*1000/(row["rate"]*row["window_ms"])
        penalty = row.get("ending_distance", 0)
        if comparable:
            # At most 4% timing equivalent. Never outrank the duration guard.
            d = row["delivery_distance"]
            penalty += .02 * (min(1,d["pitch_rms_st"]/6) + min(1,d["level_rms_db"]/12))
        return (row["reached_limit"], not .8 <= ratio <= 1.12, abs(1-ratio)+penalty)
    selected = min(pool,key=score).copy()
    selected["attempts"] = len(pool)
    selected["render_seconds"] = sum(row["render_seconds"] for row in pool)
    target = round(selected["window_ms"]*selected["rate"]/1000)
    ratio = selected["samples"]/target
    if selected["reached_limit"] or not 1 < ratio <= 1.12:
        return selected
    try:
        import numpy as np
        import parselmouth
        with wave.open(io.BytesIO(base64.b64decode(selected["audio"]))) as stream:
            samples = np.frombuffer(stream.readframes(stream.getnframes()),"<i2")/32768.
        sound = parselmouth.Sound(samples,selected["rate"])
        fit = sound.lengthen(minimum_pitch=70, maximum_pitch=500, factor=1/ratio)
        wet = fit.values[0]
    except (ImportError,RuntimeError,ValueError):
        return selected
    if abs(len(wet)-target)>2 or not np.isfinite(wet).all() or not np.any(wet):
        return selected
    wet = np.interp(np.linspace(0,len(wet)-1,target),np.arange(len(wet)),wet)
    out = io.BytesIO()
    with wave.open(out,"wb") as stream:
        stream.setparams((1,2,selected["rate"],0,"NONE","NONE"))
        stream.writeframes(np.rint(wet*32767/max(1.,np.max(np.abs(wet)))).astype("<i2").tobytes())
    if reference and selected.get("contour") == "timing":
        with tempfile.TemporaryDirectory() as work:
            output = Path(work)/"candidate.wav"
            output.write_bytes(out.getvalue())
            with wave.open(str(output),"rb") as stream:
                pcm = stream.readframes(target)
            plan = {"window_ms": selected["window_ms"],"delivery":selected["delivery"]}
            guide_delivery(reference,pcm,selected["rate"],output,plan)
            selected["contour"] = plan["contour"]
            out = io.BytesIO(output.read_bytes())
    selected.setdefault("dry_audio",selected["audio"])
    selected.update(samples=target,tempo=ratio,audio=base64.b64encode(out.getvalue()).decode("ascii"))
    return selected


def render(model, text, *, seconds=8, backend="cpu", threads=4, root=None, provider=None, expected_sha256=None, _verified=None, reference=None, seed=123):
    line = compile_line(text, seconds)
    if type(threads) is not int or not 1 <= threads <= 128:
        raise ValueError("invalid_threads")
    root = root or store_path().parent / "drama-native"
    model = Path(model).absolute()
    with project_lock(root, "drama-preview", write_status=False):
        before = _identity(model)
        if provider and provider.checked_model() == model:
            item = provider.artifact
            key = next(k for k, v in DRAMA_VARIANTS.items() if v == item)
        else:
            key, item = identify(model) if _verified is None else identify(model, _verified=_verified)
        if expected_sha256 is not None and expected_sha256 != item.sha256:
            raise ValueError("drama_model_pin_mismatch")
        integrated = (key == "local-speech.cpp" if key.startswith("local-")
                      else item.filename.startswith("Drama-35B-A3B-v3-"))
        # Only the pinned checkpoint family shares this tensor map. A local
        # GGUF with similar metadata must never enter the fixed-shape loader.
        bridge = key in {"q4-speech","q5","q6","q8","f16"} and backend in {"cpu","vulkan"}
        if bridge:
            chosen = os.environ.get("SAID_DRAMA_SPEECH_ENGINE", "drama3-lowmem")
            if key == "q4-speech":
                chosen = os.environ.get("SAID_DRAMA_Q4_SPEECH_ENGINE", chosen)
            if chosen not in {"drama3-lowmem", "speech.cpp"}:
                raise ValueError("unsupported_speech_backend")
            bridge = chosen == "drama3-lowmem"
            integrated = not bridge
        if not integrated:
            exe = ensure_runtime(root, backend)
        if _identity(model) != before:
            raise RuntimeError("model_changed")
        with tempfile.TemporaryDirectory(dir=root, prefix="voice-") as work:
            output = Path(work) / "preview.wav"
            spec = SPEC
            if bridge:
                from .speech_layout import prepare
                spec = prepare(model, Path(work), SPEC)
            if integrated:
                from . import speech_codec
                exe = speech_codec.runtime(root, backend, Path(work))
                cmd = speech_codec.arguments(exe, model, line, backend, threads, output)
            else:
                cmd = [str(exe), "--task", "tts", "--family", "fish_drama3", "--backend", backend,
                   "--mode", "offline", "--model", str(model), "--text", line["spoken"],
                   "--max-tokens", str(line["frames"]), "--threads", str(threads), "--seed", str(seed),
                   "--model-spec-override", str(spec), "--out-format", "pcm16", "--out", str(output)]
                if backend == "vulkan":
                    cmd.extend(["--device", _vulkan_device(exe)])
            plan = {}
            if reference is not None:
                if integrated:
                    raise ValueError("invalid_reference")
                cmd.extend(reference_args(reference, work))
                spoken, plan = scene_direction(reference, line["spoken"])
                if "voice_prompt" not in reference and plan.get("anchor_used") and plan.get("automatic_anchor"):
                    phrase = plan["automatic_anchor"][0]
                    idx = cmd.index("--reference-text")+1
                    cmd[idx] = cmd[idx].replace(phrase,"<whisper>"+phrase+"</whisper>",1)
                if reference.get("target_locale")=="de" and plan.get("window_ms"):
                    # The model's pacing hint is separate from the decoder safety ceiling.
                    budget = round(plan["window_ms"]*44.1/2048)+4
                    if 20<=budget<line["frames"] and len(spoken)<=90:
                        plan["pacing_frames"]=budget
                        spoken += f" [language: de] [audio tokens: {budget}]"
                cmd[cmd.index("--text")+1] = spoken
                # A short cue and its inline direction share a single frame budget.
                if reference.get("scene") and len(spoken) <= 128 and "\n" not in spoken:
                    cmd.extend(["--text-chunk-size", "128", "--text-chunk-mode", "endline"])
            seeds = []
            if (plan.get("delivery")=="possible_whisper" and 1000<=plan["window_ms"]<=4000
                    and "--text-chunk-size" in cmd and backend=="cpu"):
                # Keep the entire whisper candidate pool distinct for each alternative.
                offset = seed//1024*1024
                seeds = [seed,71+offset,983+offset]
                cmd.extend(["--request-option","batch_seeds="+",".join(map(str,seeds)),
                            "--request-option","batch_out="+str(Path(work)/"candidate")])
            started = time.monotonic()
            try:
                result = subprocess.run(cmd, cwd=SOURCE, capture_output=True, timeout=1800)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("native_render_timeout") from exc
            elapsed = time.monotonic() - started
            if result.returncode not in ((0, 3) if integrated else (0,)) or not output.is_file():
                raise RuntimeError("native_model_or_codec_error")
            if integrated:
                reached_limit = result.returncode == 3
            else:
                summaries = [line.partition(b"=")[2] for line in result.stdout.splitlines()
                             if line.startswith(b"custom_schema_output=")]
                if len(summaries) != 1:
                    raise RuntimeError("missing_native_receipt")
                report = json.loads(summaries[0])
                if seeds and report.get("schema")=="drama3_batch_v1":
                    import numpy as np
                    from scipy.io import wavfile
                    if _identity(model)!=before:
                        raise RuntimeError("model_changed")
                    rows = report["data"]["takes"]
                    pool = []
                    if [t["seed"] for t in rows]!=seeds:
                        raise RuntimeError("invalid_preview")
                    for i,take in enumerate(rows,1):
                        if any(take[k] for k in ("ended_early","stalled","reached_limit")):
                            continue
                        rate,x = wavfile.read(Path(work)/f"candidate{i}.wav")
                        if (rate!=44100 or x.ndim!=1 or x.dtype!=np.float32 or not np.isfinite(x).all()
                                or not np.any(x) or len(x)!=take["frames"]*2048 or len(x)>line["frames"]*2048):
                            raise RuntimeError("invalid_preview")
                        pcm=np.rint(np.clip(x,-1,1)*32767).astype("<i2").tobytes()
                        with wave.open(str(output),"wb") as stream:
                            stream.setparams((1,2,rate,0,"NONE","NONE"))
                            stream.writeframes(pcm)
                        detail=plan.copy()
                        guide_delivery(reference,pcm,rate,output,detail)
                        pool.append(dict(detail,seed=take["seed"],variant=key,model_sha256=item.sha256,
                            backend=backend,frame_budget=line["frames"],frames=take["frames"],samples=len(x),
                            rate=rate,render_seconds=0,review_required=True,reached_limit=False,
                            engine="drama3-lowmem",ending_distance=ending_distance(output),
                            audio=base64.b64encode(output.read_bytes()).decode("ascii")))
                    if not pool:
                        raise RuntimeError("incomplete_preview")
                    chosen=select_scene(pool,reference)
                    chosen.update(render_seconds=round(elapsed,4),candidate_frames=[t["frames"] for t in rows])
                    return chosen
                if report.get("schema") != "drama3_generation_v1" or report["data"]["failed_chunks"] != 0:
                    raise RuntimeError("incomplete_preview")
                reached_limit = report["data"]["reached_limit"]
            if _identity(model) != before:
                raise RuntimeError("model_changed")
            with wave.open(str(output), "rb") as wav:
                samples, rate = wav.getnframes(), wav.getframerate()
                pcm = wav.readframes(samples)
                frames = (samples + 2047) // 2048 if integrated else report["data"]["frames"]
                if (rate != 44100 or wav.getnchannels() != 1 or wav.getsampwidth() != 2
                        or (not integrated and samples != frames * 2048) or samples > line["frames"] * 2048 or not any(pcm)
                        or len(pcm) != samples * wav.getnchannels() * wav.getsampwidth()):
                    raise RuntimeError("invalid_preview")
            if not reached_limit:
                guide_delivery(reference, pcm, rate, output, plan)
            if plan.get("delivery") == "possible_whisper":
                plan["ending_distance"] = ending_distance(output)
            return {**plan, "variant": key, "model_sha256": item.sha256, "backend": backend,
                    "frame_budget": line["frames"], "frames": frames, "samples": samples, "rate": rate,
                    "render_seconds": round(elapsed, 4), "review_required": True,
                    "reached_limit": reached_limit,
                    "engine": "speech.cpp" if integrated else "drama3-lowmem",
                    "audio": base64.b64encode(output.read_bytes()).decode("ascii")}
