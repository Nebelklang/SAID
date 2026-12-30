"""Two context windows per speech island. All indices are mono 16 kHz samples."""
import re

from .cascade import _normalized

RATE = 16000
VERSION = "offset-speech-v4"


def _loop_hint(text):
    """Flag possible loops for listening only. Retain the entire transcript."""
    tokens = re.findall(r"[^\W_]+", text.casefold())
    for width in range(1, min(8, len(tokens) // 4) + 1):
        for i in range(len(tokens) - 4 * width + 1):
            phrase = tokens[i:i + width]
            if phrase * 4 == tokens[i:i + 4 * width] and any(t.isalpha() for t in phrase):
                return True
    # In unspaced scripts, require a multi-character loop dominating the cue.
    compact = "".join(tokens)
    if not re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", compact):
        return False
    for hit in re.finditer(r"([^\W\d_]{2,24})\1{3,}", compact):
        if len(hit[0]) * 3 >= len(compact) * 2:
            return True
    return False


def dialogue_pcm(pcm, separate):
    """Leave a second of context on either side of each bounded separation job."""
    import numpy as np
    raw = np.frombuffer(pcm, dtype="<i2")
    result = np.zeros_like(raw)
    step = 24 * RATE
    for start in range(0, len(raw), step):
        end = min(start + step, len(raw))
        if not raw[start:end].any():
            continue
        a, b = max(0, start - RATE), min(len(raw), end + RATE)
        block = raw[a:b].astype("float32")[:, None] / 32768
        voice = separate(block, RATE)
        if voice.shape != block.shape or not np.isfinite(voice).all():
            raise ValueError("Invalid separated signal")
        result[start:end] = np.clip(np.rint(voice[start-a:end-a,0]*32768), -32768, 32767)
    return result.tobytes()


def islands(pcm, *, recognizer_defaults=False):
    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    audio = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    options = VadOptions() if recognizer_defaults else VadOptions(
        threshold=.35, min_speech_duration_ms=100, max_speech_duration_s=12,
        min_silence_duration_ms=550, speech_pad_ms=0)
    return [(v["start"], v["end"]) for v in get_speech_timestamps(audio, options, sampling_rate=RATE)]


def recognize(pcm, decode, *, separate=None, missed=None):
    if not pcm.strip(b"\0"):
        return []
    if separate:
        pcm = dialogue_pcm(pcm, separate)
    windows = islands(pcm)
    output = []
    size = len(pcm)//2
    for i, (start, end) in enumerate(windows):
        first = (windows[i-1][1]+start)//2 if i else 0
        last = (windows[i+1][0]+end)//2 if i+1 < len(windows) else size
        readings = []
        for before, after in ((3200, 8000), (8800, 2880)):
            # Use different zero padding at file boundaries, never adjacent dialogue.
            left, right = max(first,start-before), min(last,end+after)
            pad = before-(start-left)
            audio = bytes(2*pad)+pcm[left*2:right*2]+bytes(2*(end+after-right))
            spans = []
            for part in decode(audio):
                a = max(left, part["start_sample"] + start-before)
                b = min(right, part["end_sample"] + start-before)
                if a < b and min(end,b) > max(start,a) and part["text"].strip():
                    spans.append(dict(part, start_sample=a, end_sample=b))
            readings.append(spans)
        primary, alternate = readings
        words = [" ".join(s["text"].strip() for s in group) for group in readings]
        if not primary and not alternate:
            if missed is not None:
                missed.append((start,end))
            continue
        def lexical(text):
            return tuple(filter(None, map(_normalized, text.split())))

        agree = bool(lexical(words[0])) and lexical(words[0]) == lexical(words[1])
        drift = len(primary) != len(alternate) or any(
            abs(a[key]-b[key]) > RATE//4
            for a,b in zip(primary, alternate) for key in ("start_sample","end_sample")
        )
        for group in readings:
            for span in group:
                a,b = span["start_sample"],span["end_sample"]
                if 2*(min(end,b)-max(start,a)) < b-a:
                    drift = True
        repeat = _loop_hint(words[0] or words[1])
        flag = "repeat" if repeat else "disagree" if not agree else "timing" if drift else "agree"
        if flag == "agree" and any(s.get("review_required") for group in readings for s in group):
            flag = "review"
        for span in primary or alternate:
            output.append(dict(span, comparison=flag))
    return output
