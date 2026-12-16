"""Detect a speech template from bytes. Do not select a codec by console or suffix."""
import struct
from hashlib import sha256
from math import gcd

from . import port_adx
from .voice_wav import pcm16

MAX_SAMPLES = 3_000_000


def _wav(data):
    if (len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE"
            or int.from_bytes(data[4:8], "little") != len(data) - 8):
        raise ValueError("wav")
    offset, fmt, span, count = 12, None, None, 0
    while offset < len(data):
        if offset + 8 > len(data) or count >= 128:
            raise ValueError("wav")
        tag, size = struct.unpack_from("<4sI", data, offset)
        start = offset + 8
        offset = start + size + size % 2
        count += 1
        if offset > len(data):
            raise ValueError("wav")
        if tag == b"fmt " and not fmt and size in (16, 18):
            code, ch, rate, speed, align, bits = struct.unpack_from("<HHIIHH", data, start)
            if (code != 1 or bits != 16 or ch not in (1, 2) or not 8000 <= rate <= 192000
                    or speed != rate * align or align != ch * 2 or any(data[start+16:start+size])):
                raise ValueError("wav")
            fmt = (rate, ch)
        elif tag == b"data" and fmt and not span and size and size % (2 * fmt[1]) == 0:
            span = (start, start + size)
        elif tag not in (b"JUNK", b"LIST", b"bext", b"iXML", b"PAD "):
            raise ValueError("wav")
    if not span:
        raise ValueError("wav")
    return dict(rate=fmt[0], channels=fmt[1], frames=(span[1]-span[0]) // (2*fmt[1])), span


def _recording(data):
    """Read-only inputs. Keep the edit clock from the supplied source."""
    if data.startswith(b"fLaC"):
        if (len(data)<42 or data[4]&127 or int.from_bytes(data[5:8],"big")!=34):
            raise ValueError("flac")
        clock = int.from_bytes(data[18:26],"big")
        rate = clock>>44
        ch = 1+((clock>>41)&7)
        frames = clock & ((1<<36)-1)
        bits = 1+((clock>>36)&31)
        if ch>2 or not 8000<=rate<=192000 or not frames or bits not in (16,24):
            raise ValueError("flac")
    else:
        if (len(data)<58 or data[:4]!=b"RIFF" or data[8:16]!=b"WAVEfmt "
                or int.from_bytes(data[4:8],"little")!=len(data)-8
                or data[36:46]!=b"\0\0fact\x04\0\0\0" or data[50:54]!=b"data"):
            raise ValueError("float")
        size, kind, ch, rate, speed, align, bits = struct.unpack_from("<IHHIIHH",data,16)
        frames = int.from_bytes(data[46:50],"little")
        if (size!=18 or kind!=3 or ch not in (1,2) or not 8000<=rate<=192000
                or align!=4*ch or speed!=rate*align or bits!=32 or not frames
                or len(data)!=58+frames*align or int.from_bytes(data[54:58],"little")!=frames*align):
            raise ValueError("float")
    return dict(rate=rate,channels=ch,frames=frames,input_only=True,bits=bits)


def _recording_pcm(data,info):
    try:
        import numpy as np
        if info["format"]=="flac":
            import io
            import soundfile
            with soundfile.SoundFile(io.BytesIO(data)) as f:
                if (f.format!="FLAC" or f.frames!=info["frames"] or f.channels!=info["channels"]
                        or f.samplerate!=info["rate"] or f.subtype!="PCM_"+str(info["bits"])):
                    raise ValueError("unsupported")
                pcm = f.read(info["frames"], dtype="float32",always_2d=True)
                if len(pcm)!=info["frames"]:
                    raise ValueError("duration")
        else:
            pcm = np.frombuffer(data,dtype="<f4",offset=58)
    except (ImportError,RuntimeError,OSError) as exc:
        raise ValueError("decoder") from exc
    if not np.isfinite(pcm).all() or pcm.min() < -1 or pcm.max() > 1:
        raise ValueError("peak")
    return np.minimum(np.rint(pcm*32768),32767).astype("<i2").tobytes()


def _codec(kind):
    if kind == "adx":
        return port_adx.inspect_adx, port_adx.decode_adx, port_adx.encode_adx
    if kind == "vag":
        from . import port_vag
        return port_vag.inspect_vag, port_vag.decode_vag, port_vag.encode_vag
    if kind == "dsp":
        from . import port_dsp
        return port_dsp.inspect_dsp, port_dsp.decode_dsp, port_dsp.encode_dsp
    raise ValueError("unknown")


def describe(data):
    """Report tentative signatures separately from validated, writable layouts."""
    kind = next((name for sig, name in (
        (b"RIFF", "wav"), (b"fLaC", "flac"), (b"\x80\x00", "adx"), (b"VAGp", "vag"),
        (b"AIXF", "aix"), (b"AFS2", "afs2"), (b"OggS", "ogg"),
        (b"CPK ", "cpk"), (b"FSB", "fsb"), (b"BKHD", "bnk"),
        (b"AFS\0", "afs"), (b"gcaxDTPK", "gcax")
    ) if data.startswith(sig)), "unknown")
    if kind=="wav" and data[20:22]==b"\x03\x00":
        kind = "float32"
    if kind == "adx" and data[4:5] in (b"\x10", b"\x11"):
        kind = "ahx"
    if kind == "unknown" and len(data) > 96:
        # DSP has no magic. Require a coherent sample/nibble relationship first.
        samples, nibbles, rate = struct.unpack_from(">III", data)
        if samples and nibbles == samples + 2 * ((samples+13)//14) and 8000 <= rate <= 96000:
            kind = "dsp"
    result = {"format":kind, "bytes":len(data), "sha256":sha256(data).hexdigest()}
    try:
        if kind in ("flac","float32"):
            info = _recording(data)
        else:
            info = _wav(data)[0] if kind == "wav" else _codec(kind)[0](data)
    except (ValueError, ImportError, struct.error):
        # A marked take is a read-only input. Never treat its trailer as game padding.
        if kind in ("wav", "float32") and b"sAID" in data:
            from said.core.wav_mark import restore_wav
            try:
                clean = restore_wav(data)
                grid = _wav(clean)[0] if kind == "wav" else _recording(clean)
            except ValueError:
                pass
            else:
                result.update(grid, marked=True)
                result["input_only"] = True
                if grid["frames"] * grid["channels"] > MAX_SAMPLES:
                    result["issue"] = "length"
                return result
        result["issue"] = "unsupported"
    else:
        result.update(info)
        if info["frames"] * info["channels"] > MAX_SAMPLES:
            result["issue"] = "length"
    return result


def decode(data, info):
    if "issue" in info:
        raise ValueError(info["issue"])
    if info.get("marked"):
        from said.core.wav_mark import restore_wav
        data = restore_wav(data)
    if info.get("input_only") and info["format"] != "wav":
        return _recording_pcm(data,info)
    if info["format"] == "wav":
        a, b = _wav(data)[1]
        return data[a:b]
    return _codec(info["format"])[1](data)


def compatible(source, target, fold):
    if source.get("issue") or target.get("issue"):
        raise ValueError(source.get("issue") or target["issue"])
    if target.get("input_only"):
        raise ValueError("input_only")
    if source["channels"] > target["channels"] and not fold:
        raise ValueError("stereo")
    rate, out = source["rate"], target["rate"]
    if max(rate, out) // gcd(rate, out) > 1024:
        raise ValueError("rates")
    used = (source["frames"] * out + rate - 1) // rate
    if used > target["frames"]:
        raise ValueError("duration")
    return target["frames"] - used


def convert(data, source, template, target, fold):
    padding = compatible(source, target, fold)
    if source["sha256"] == target["sha256"]:
        raise ValueError("unchanged")
    raw = decode(data, source)
    sc, tc = source["channels"], target["channels"]
    if sc != tc or source["rate"] != target["rate"]:
        try:
            import numpy as np
        except ImportError as exc:
            raise ValueError("converter") from exc
        block = np.frombuffer(raw, dtype="<i2").reshape(-1, sc).astype("<f4") / 32768
        if sc > tc:
            mono = block.mean(axis=1)
            if float(np.mean(mono ** 2)) < float(np.mean(block ** 2)) * .01:
                raise ValueError("phase")
            block, sc = mono, 1
        raw = pcm16(block.astype("<f4").tobytes(), source["rate"], sc,
                    target["rate"], tc, max_frames=target["frames"])
    if not raw.strip(b"\0"):
        raise ValueError("silent")
    raw += bytes(padding * tc * 2)
    if len(raw) != target["frames"] * tc * 2:
        raise ValueError("duration")
    kind = target["format"]
    if kind == "wav":
        a, b = _wav(template)[1]
        result = template[:a] + raw + template[b:]
    else:
        try:
            result = _codec(kind)[2](template, raw)
        except ValueError as exc:
            raise ValueError("encode") from exc
    check = describe(result)
    if (any(check.get(k) != target[k] for k in ("rate","channels","frames","format","bytes"))
            or result == template or check.get("issue")):
        raise ValueError("verify")
    heard = decode(result, check)
    if len(heard) != len(raw) or not heard.strip(b"\0"):
        raise ValueError("verify")
    if kind == "wav" and raw != heard:
        raise ValueError("verify")
    return result, {"sha256":check["sha256"], "decoded_sha256":sha256(heard).hexdigest(),
                    "padding_frames":padding, "lossy":kind != "wav"}

def correlate(reference, original, target, candidates, budget):
    """Compare original takes at 8 kHz, never the translated recording.

    This is only a candidate, even for near-identical signals. A partial candidate
    search must never turn an ambiguous comparison into a unique suggestion.
    """
    if original.get("issue") or not 0.18 <= original["frames"] / original["rate"] <= 8:
        return None
    duration = original["frames"] / original["rate"]
    pool = [s for s in candidates if not s.get("issue") and
            abs(s["frames"]/s["rate"] - duration) <= 0.08]
    cost = sum(s["frames"]*s["channels"] for s in [original,*pool])
    if not pool or len(pool)>12 or cost > budget[0]:
        return None
    budget[0] -= cost
    try:
        import numpy as np
        from scipy.signal import resample_poly, correlate as cross
    except ImportError:
        return None

    def feature(clip, row):
        rate = row["rate"]
        block = np.frombuffer(decode(clip,row),dtype="<i2").reshape(-1,row["channels"])
        channel = block.astype(np.float64).mean(axis=1)
        factor = gcd(rate,8000)
        if max(rate,8000)//factor>1024:
            raise ValueError("rates")
        signal = resample_poly(channel,8000//factor,rate//factor)
        signal -= signal.mean()
        norm = np.linalg.norm(signal)
        if norm < 64*len(signal)**0.5:
            raise ValueError("quiet")
        return signal/norm

    try:
        src = feature(reference,original)
        results = []
        for slot in pool:
            offset = slot["offset"]
            dst = feature(target[offset:offset+slot["size"]],slot)
            corr = cross(dst,src,method="fft")
            start = len(src)-1
            peak = float(np.max(corr[start-320:start+321]))
            results.append((peak,slot["index"]))
    except (ValueError,ArithmeticError):
        return None
    results.sort(reverse=True)
    if results[0][0] < .94 or (len(results)>1 and results[0][0]-results[1][0]<.1):
        return None
    return results[0][1], round(min(results[0][0],1),4)

