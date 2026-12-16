"""Offset recognition never treats agreement as human approval."""
from said.dialogue import speech_windows as windows
import pytest


@pytest.mark.parametrize("line,expected", [
    ("hello there! " * 4, "repeat"),
    ("Thank you for watching. " * 4, "repeat"),
    ("\u3042\u308a\u304c\u3068\u3046\u3002" * 4, "repeat"),
    ("\u8c22\u8c22" * 4, "repeat"),
    ("Nein!Nein!Nein!Nein!", "repeat"),
    ("2026 10000000", "agree"),
    ("1 1 1 1", "agree"),
    ("Na, na, na!", "agree"),
    ("\u306f\u306f\u306f\u306f", "agree"),
    ("I know you know I know you know", "agree"),
])
def test_review_repeated_phrases_without_dropping_words(monkeypatch, line, expected):
    monkeypatch.setattr(windows, "islands", lambda chunk: [(0, 16000)])

    def decode(chunk):
        start = chunk.index(b"\x01") // 2
        return [dict(text=line, start_sample=start, end_sample=start + 16000)]

    result = windows.recognize(b"\x01\x00" * 16000, decode)
    assert [s["text"] for s in result] == [line]
    assert result[0]["comparison"] == expected


@pytest.mark.parametrize("suffix,position,valid", [
    (".bk2", "123", True), (".bik", "123", True), (".bik2", "123", True),
    (".bk2", "124", False), (".bk2", "N/A", False), (".mp4", "123", False),
])
def test_packet_clock_requires_same_bink_packet(monkeypatch, tmp_path, suffix, position, valid):
    import io
    from unittest.mock import MagicMock
    from said.dialogue import readers

    monkeypatch.delenv("SAID_BINK_TOOLS", raising=False)
    process = MagicMock()
    process.__enter__.return_value = process
    process.wait.return_value = process.poll.return_value = 0
    process.stdout = io.BytesIO((
        "stream_index=3|pts=0|nb_samples=1920|pkt_pos=123\n"
        f"stream_index=3|pts=N/A|nb_samples=1920|pkt_pos={position}\n"
    ).encode())
    def start(args, **kwargs):
        assert args[args.index("-select_streams") + 1] == "3"
        return process
    monkeypatch.setattr(readers.subprocess, "Popen", start)
    track = dict(index=3, sample_rate="48000", time_base="1/48000")
    args = (tmp_path / ("test" + suffix), track, 16000, 1280)
    if valid:
        assert readers.audio_origin(*args) == 0
    else:
        with pytest.raises(ValueError):
            readers.audio_origin(*args)


def test_bink_dialogue_uses_bound_decoder_and_stream(monkeypatch, tmp_path):
    import io
    import os
    from said.dialogue import readers

    executable = tmp_path / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    executable.touch()
    monkeypatch.setenv("SAID_BINK_TOOLS", str(tmp_path))
    track = dict(index=3, sample_rate="48000", channels=2, type="audio", time_base="1/48000")
    monkeypatch.setattr(readers, "_frame_clock", lambda path, selected: (1920, 3840))

    def capture(args, size, timeout):
        assert args[0] == str(executable.resolve())
        assert args[args.index("-map") + 1] == "0:3"
        return bytes(size)

    monkeypatch.setattr(readers, "_bounded_output", capture)
    result = readers.dialogue_pcm(tmp_path / "test.bk2", track, io.BytesIO(), "unused")
    assert result["samples"] == 3840 and result["first_pts"] == 1920


def test_silence_never_starts_inference():
    def unexpected(*args):
        pytest.fail("unnecessary inference")
    assert windows.recognize(bytes(32000), unexpected, separate=unexpected) == []


@pytest.mark.parametrize("other,flag", [("Hello!", "agree"), ("Yellow", "disagree"), ("", "disagree")])
def test_shifted_passes_and_gap(monkeypatch, other, flag):
    calls = []
    rate = windows.RATE
    source = b"\x01\x00"*rate
    pcm = source + bytes(58*rate*2) + source
    monkeypatch.setattr(windows, "islands", lambda chunk: [(0,rate),(59*rate,60*rate)])
    def decode(chunk):
        calls.append(len(chunk)//2)
        shift = chunk.index(b"\x01")//2
        text = "Hello" if len(calls)%2 else other
        return [dict(text=text, start_sample=shift, end_sample=shift+rate)] if text else []
    result = windows.recognize(pcm,decode)
    assert len(calls)==4 and sum(calls)<8*rate
    assert [r["start_sample"] for r in result]==[0,59*rate]
    assert [r["comparison"] for r in result]==[flag,flag]


def test_short_separation_windows_keep_the_clock():
    np = pytest.importorskip("numpy")
    calls = []
    def separate(data,rate):
        calls.append(len(data))
        return data
    x = np.zeros(74*windows.RATE,dtype="<i2")
    x[:25*windows.RATE] = -1200
    x[-1] = 123
    assert windows.dialogue_pcm(x.tobytes(),separate)==x.tobytes()
    assert len(calls)==3 and max(calls)<=26*windows.RATE


@pytest.mark.parametrize("cut", [True, False])
def test_internal_timing_and_barely_touching_voice(monkeypatch, cut):
    monkeypatch.setattr(windows, "islands", lambda chunk: [(10000, 80000)])
    calls = iter([(3200, 10000), (8800, 41000)])
    def decode(chunk):
        start, boundary = next(calls)
        if not cut:
            return [dict(text="Hi", start_sample=start-3200, end_sample=start+1)]
        return [dict(text="Hi", start_sample=start, end_sample=start+boundary),
                dict(text="there", start_sample=start+boundary, end_sample=start+65000)]
    result = windows.recognize(b"\x01\x00"*96000,decode)
    assert result and all(r["comparison"]=="timing" for r in result)


def test_missing_speech_is_retained_for_review(monkeypatch):
    monkeypatch.setattr(windows, "islands", lambda chunk: [(1000, 3000)])
    missed = []
    assert windows.recognize(b"\x01\x00"*16000,lambda block: [], missed=missed) == []
    assert missed == [(1000,3000)]


def test_resident_ownership_and_idle_shutdown(monkeypatch):
    import threading
    from said.dialogue.nemo_asr import LocalEngine
    worker = LocalEngine.__new__(LocalEngine)
    worker.lock, worker.depth, worker.idle = threading.RLock(), 0, None
    worker.process = object()
    closed = []
    def close():
        closed.append(worker.process)
        worker.process = None
    monkeypatch.setattr(worker,"close",close)
    with worker.resident(keep_warm=True):
        with worker.resident():
            assert worker.depth == 2
    old = worker.idle
    assert old is not None and not closed
    with worker.resident():
        assert old.finished.is_set()
        worker._expire()
        assert not closed
    assert len(closed) == 1


def test_double_agreement_keeps_recognizer_warning(monkeypatch):
    monkeypatch.setattr(windows, "islands", lambda chunk: [(0,16000)])
    def decode(chunk):
        start = chunk.index(b"\x01")//2
        return [dict(text="Hello", start_sample=start, end_sample=start+16000,review_required=True)]
    assert windows.recognize(b"\x01\x00"*16000,decode)[0]["comparison"]=="review"


def test_only_worker_failure_can_trigger_fallback():
    from types import SimpleNamespace
    from said.dialogue.cascade import Cascade
    from said.dialogue.nemo_asr import WorkerUnavailable
    from said.dialogue.service import AudioMismatch
    engine = Cascade.__new__(Cascade)
    engine.languages, engine.ffmpeg = {"en"},None
    engine.secondary = lambda *args: {"text":"Hello"}
    job = SimpleNamespace(locale="en",expected_text_sha256=None)
    def fail(*args):
        raise error
    engine.primary = SimpleNamespace(transcribe=fail)
    error = WorkerUnavailable()
    assert engine(job,None)["review_required"]
    error = AudioMismatch()
    with pytest.raises(AudioMismatch):
        engine(job,None)
