"""Local-only speech adapter for the standalone SDK."""
from pathlib import Path
import stat
import subprocess
from types import SimpleNamespace
from ..core.provenance import file_generation, hash_file


def regular_file_generation(path, *, reference, purpose):
    st = Path(path).lstat()
    if not stat.S_ISREG(st.st_mode) or getattr(st,"st_file_attributes",0) & 1024:
        raise ValueError("Expected a regular local file")
    return file_generation(Path(path), st)


def verified_source_hash(path, cache):
    path = Path(path)
    def stamp():
        return regular_file_generation(path,reference=path.name,purpose="speech")
    before = stamp()
    key = (str(path),before)
    if key not in cache:
        digest = hash_file(path)
        if stamp()!=before:
            raise ValueError("File changed during verification")
        cache[key]=digest
    return cache[key]


def resolve_faster_whisper_model(model):
    from ..core.model_setup import faster_whisper_missing_files
    root = Path(model).resolve(strict=True)
    if not root.is_dir() or faster_whisper_missing_files(root):
        raise ValueError("Incomplete local speech model")
    return root


def faster_whisper_artifact_hashes(root, cache):
    from ..core.model_setup import FASTER_WHISPER_FILES
    files = set(FASTER_WHISPER_FILES) | {"preprocessor_config.json","vocabulary.txt","vocabulary.json"}
    return {name:verified_source_hash(root/name,cache) for name in sorted(files)
            if name in FASTER_WHISPER_FILES or (root/name).is_file()}


class LocalFasterWhisper:
    def __init__(self, model, *, device, compute_type, file_hash_cache=None, cpu_threads=0):
        from faster_whisper import WhisperModel
        self.model = WhisperModel(str(resolve_faster_whisper_model(model)), device=device,
                                  compute_type=compute_type, cpu_threads=cpu_threads, local_files_only=True)

    def transcribe_window(self, source, language, *, start=None, end=None, sample_window=None, ffmpeg_bin=None, detect_language=False):
        import numpy as np
        if sample_window is not None:
            first,last=sample_window
            if start is not None or end is not None or not 0<=first<last:
                raise ValueError("Invalid sample window")
            bounds=["-af",f"atrim=start_sample={first}:end_sample={last},asetpts=PTS-STARTPTS"]
        else:
            if not 0<=start<end:
                raise ValueError("Invalid time window")
            bounds=["-ss",str(start),"-t",str(end-start)]
        raw=subprocess.run([str(ffmpeg_bin or "ffmpeg"),"-nostdin","-v","error","-i",str(source),
                            "-map","0:a:0",*bounds,"-ac","1","-ar","16000","-f","s16le","pipe:1"],
                           check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180).stdout
        if not raw:
            return []
        audio=np.frombuffer(raw,dtype="<i2").astype("float32")/32768
        segments,info=self.model.transcribe(audio,language=None if detect_language else language.lower(),word_timestamps=True,
            condition_on_previous_text=False,vad_filter=True,hallucination_silence_threshold=3.0,beam_size=5)
        if detect_language:
            if getattr(info,"duration_after_vad",None)==0:
                raise ValueError("no_activity")
            if ((language != "auto" and info.language != language.lower())
                    or not .5 <= info.language_probability <= 1):
                raise ValueError("voice_language")
            # A partial transcript can change the meaning of the whole line.
            segments = list(segments)
            if any(not (0 <= s.no_speech_prob < .6 and s.avg_logprob > -1) for s in segments):
                raise ValueError("voice_review")
        return [SimpleNamespace(start_seconds=s.start,end_seconds=s.end,text=s.text,
                detected_language=info.language if detect_language else None,
                words=[SimpleNamespace(start_seconds=w.start,end_seconds=w.end,text=w.word)
                       for w in s.words or ()]) for s in segments]
