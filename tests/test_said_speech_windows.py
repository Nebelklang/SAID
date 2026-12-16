"""Offset recognition never treats agreement as human approval."""
from said.dialogue import speech_windows as windows
import pytest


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
