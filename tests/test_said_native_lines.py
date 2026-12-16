"""Synthetic checks of the local speech review and repair contract."""
from pathlib import Path

import pytest

from said.native import line_pipeline as LP

np = pytest.importorskip("numpy")
sf = pytest.importorskip("soundfile")
from said.native import line_repair as LR

SR = 16000


def take(path, seconds, cut):
    t = np.arange(int(seconds * SR)) / SR
    y = 0.3 * np.sin(2 * np.pi * 200 * t)
    if not cut:
        k = int(0.15 * SR)
        y[-k:] *= np.linspace(1, 0.001, k)
    sf.write(str(path), np.concatenate([y, np.zeros(int(0.3 * SR))]), SR)
    return str(path)


class Mock:
    """Stage implementations around real checks (line_repair.speech_end_cut / diagnose); defects are scripted per attempt."""

    def __init__(self, tmp, script, island_s=2.0):
        self.tmp, self.script, self.island_s, self.calls = tmp, script, island_s, []
        self.refs, self.scores = [], []

    def stages(self):
        return {k: getattr(self, k) for k in LP.Engine.REQUIRED}

    def pronounce(self, text, lang, line):
        self.calls.append(("pronounce", text))
        return {"spoken_text": text.replace("CD", "<|phoneme_start|>synthetic<|phoneme_end|>"), "decisions": [{"CD": "synthetic"}]}

    def generate(self, pronounced, attempt, line):
        key = ("short" if "shortened" in str(self.calls) else "") + str(attempt)
        defect = self.script.get(key, self.script.get(str(attempt), "good"))
        self.calls.append(("generate", attempt, defect))
        self.refs.append((line.get("reference"), line.get("reference_text")))
        self.contracts = getattr(self, "contracts", []) + [line.get("timing_contract")]
        seconds = 3.5 if defect == "overrun" else 2.0
        heard = line["text"] if defect not in ("truncated", "missing_word") else line["text"].rsplit(" ", 1)[0]
        audio = take(Path(self.tmp) / f"g{len(self.calls)}.wav", seconds, cut=(defect == "truncated"))
        return {"audio": audio, "heard": heard, "heard_second": heard, "spoken_text": pronounced["spoken_text"],
                "frames": 40, "budget": 40 if defect == "truncated" else 60}

    def verify(self, generated, line):
        y, sr = sf.read(generated["audio"])
        sounding = 0.0
        db = 20 * np.log10(np.abs(y) + 1e-9)
        on = np.flatnonzero(db > db.max() - 35)
        sounding = (on[-1] - on[0]) / sr if len(on) else 0.0
        d = LR.diagnose(line["text"], generated["heard"], "en", y, sr, frames=generated.get("frames"), budget=generated.get("budget"),
                        island_s=self.island_s, sounding_s=sounding, heard_second=generated.get("heard_second"))
        return {"ok": d["cause"] == "passed", **d}

    def repair_tail(self, generated, verdict, line):
        self.calls.append(("repair_tail",))
        return {"audio": take(Path(self.tmp) / f"r{len(self.calls)}.wav", 2.0, cut=False), "heard": line["text"],
                "heard_second": line["text"], "frames": 40, "budget": 60}

    def shorten(self, text, verdict, line):
        self.calls.append(("shorten", text))
        line["text"] = text.rsplit(" ", 1)[0] + " monitor"
        self.calls.append(("shortened",))
        return line["text"]

    def sync(self, verified, line):
        self.calls.append(("sync", tuple(verified.get("donors") or ())))
        return {"audio": verified["audio"], "lipsync": {"iou": 0.9}, "status": "synchronized"}

    def recheck(self, synced, line):
        y, sr = sf.read(synced["audio"])
        return {"ok": not LR.speech_end_cut(y, sr)["cut"]}

    def error_map(self, synced, line):
        return {"findings": []}

    def wording(self, synced, line):
        n = sum(1 for c in self.calls if c[0] == "wording")
        self.calls.append(("wording",))
        u = self.script.get("transcript", {}).get(n, "passed")
        return {"ok": u == "passed", "decision": u}

    def score(self, failed, line, attempt, text):
        self.scores.append((failed.get("audio"), attempt, text))
        if self.script.get("gate") == "failed":
            return {"error": "score gate failed", "gate": {"decision": "failed"}}
        self.lines_seen = getattr(self, "lines_seen", []) + [dict(line)]
        ref = Path(self.tmp) / f"score-{line['id']}-v{attempt}-{len(self.scores)}.wav"
        ref.write_bytes(b"RIFF")
        if self.script.get("gate") == "without":
            return {"file": str(ref)}
        return {"file": str(ref), "gate": {"decision": "ok"},
                "line_fields": {"score_groups": [[0.1, 1.0 + attempt]]}}

    def timing_contract(self, failed, line, attempt):
        self.contract_calls = getattr(self, "contract_calls", []) + [(failed.get("raw"), attempt)]
        rows = Path(self.tmp) / f"contract-{attempt}.rows.json"; rows.write_text("[]", encoding="utf-8")
        return {"teacher": str(rows), "frames": 40, "source": failed.get("raw")}

    def local_sync(self, synced, error_map, line):
        fails = self.script.get("local", 0)
        n = sum(1 for c in self.calls if c[0] == "local_sync")
        self.calls.append(("local_sync",))
        if n < fails or n in self.script.get("local_mismatch", ()):
            return {"ok": False, "decision": "failed", "remedy": self.script.get("local_remedy", "more_candidates")}
        return {"ok": True, "decision": "ok"}

    def accept(self, synced, gates, line):
        self.accept_lines = getattr(self, "accept_lines", []) + [dict(line)]
        ok = all(g.get("ok", True) for g in (gates["recheck"], gates["transcript"], gates["local"]))
        if ok and self.script.get("conflict") and "score" in str(line.get("reference")):
            return {"ok": False, "remedy": self.script.get("conflict_remedy", "human_review"), "rank": 2.0, "reason": "conflict:voice",
                    "holistic": {"ok": False, "conflicts": ["voice"]}}
        return {"ok": ok, "remedy": gates["local"].get("remedy"), "rank": 1.0 if ok else 0.0, "reason": None if ok else "local"}


def run_scored(tmp_path, script, max_attempts=3, contract=False):
    m = Mock(tmp_path, script)
    line = {"id": "z1", "text": "hook it up to a PC monitor", "lang": "en", "reference": "original.wav"}
    extra = {"timing_contract": m.timing_contract} if contract else {}
    final = LP.Engine({**m.stages(), "score": m.score, **extra}, max_attempts=max_attempts).run_line(line)
    return final, m, final.chain


def run(tmp_path, script, text="hook it up to a PC monitor"):
    m = Mock(tmp_path, script)
    line = {"id": "z1", "text": text, "lang": "en"}
    final = LP.Engine(m.stages()).run_line(line)
    return final, m, final.chain


def test_a_good_take_passes_every_mandatory_stage(tmp_path):
    final, m, r = run(tmp_path, {})
    assert final.kind == "accepted" and LP.Engine.check_chain(final)
    assert r[-1][0] == "acceptance"


def test_a_cut_ending_is_repaired_by_the_free_last_word_not_by_more_seeds(tmp_path):
    final, m, _ = run(tmp_path, {"1": "truncated"})
    assert ("repair_tail",) in m.calls and sum(1 for c in m.calls if c[0] == "generate") == 1
    assert final.payload["history"][0]["decision"]["cause"] == "budget_cut"


def test_a_dropped_word_gets_a_new_attempt(tmp_path):
    final, m, _ = run(tmp_path, {"1": "missing_word", "2": "good"})
    assert [c[2] for c in m.calls if c[0] == "generate"] == ["missing_word", "good"]


def test_too_long_a_translation_is_cut_and_goes_through_the_pronunciation_contract_again(tmp_path):
    final, m, _ = run(tmp_path, {"1": "overrun", "short1": "good"})
    pron = [c for c in m.calls if c[0] == "pronounce"]
    assert len(pron) == 2 and pron[1][1].endswith("monitor")
    assert "translation_shortened" in [s for s, _ in final.chain]


def test_a_line_that_never_passes_is_refused_and_nothing_is_released(tmp_path):
    with pytest.raises(LP.Rejected):
        run(tmp_path, {"1": "missing_word", "2": "missing_word", "3": "missing_word"})


def test_a_renderer_that_ignores_the_pronounced_text_breaks_the_line(tmp_path):
    m = Mock(tmp_path, {})
    orig = m.generate
    m.generate = lambda p, a, l: {**orig(p, a, l), "spoken_text": "raw text"}
    with pytest.raises(ValueError):
        LP.Engine(m.stages()).run_line({"id": "z", "text": "a PC monitor", "lang": "en"})


def test_artifacts_cannot_be_forged_and_a_chain_without_checks_is_refused(tmp_path):
    with pytest.raises(TypeError):
        LP.Artifact("accepted", "z", {}, "", "", (), None)
    final, _, _ = run(tmp_path, {})
    forged = LP._make("accepted", "z", {"audio": "x"}, None, "acceptance")
    with pytest.raises(LP.Rejected):
        LP.Engine.check_chain(forged)


def test_a_production_path_may_not_leave_a_stage_out(tmp_path):
    stages = Mock(tmp_path, {}).stages()
    stages.pop("recheck")
    with pytest.raises(ValueError):
        LP.Engine(stages)


def test_sync_that_reintroduces_a_cut_is_caught_by_the_recheck(tmp_path):
    m = Mock(tmp_path, {})
    m.sync = lambda v, l: {"audio": take(Path(tmp_path) / "s.wav", 2.0, cut=True), "lipsync": {"iou": 0.9}}
    with pytest.raises(LP.Rejected):
        LP.Engine(m.stages()).run_line({"id": "z", "text": "a PC monitor", "lang": "en"})


def test_many_lines_run_in_rounds_with_one_batch_per_round(tmp_path):
    m = Mock(tmp_path, {"1": "missing_word", "2": "good"})
    batches = []
    def gen_batch(items):
        batches.append(len(items))
        return [m.generate(*it) for it in items]
    stages = {**m.stages(), "generate_batch": gen_batch}
    lines = [{"id": f"z{k}", "text": "hook it up to a PC monitor", "lang": "en"} for k in range(3)]
    out = LP.Engine(stages).run_lines(lines)
    assert all(o.kind == "accepted" for o in out.values())
    assert batches == [3, 3]


def test_no_shorter_wording_means_a_new_attempt_not_a_loop(tmp_path):
    m = Mock(tmp_path, {"1": "overrun", "2": "good"})
    m.shorten = lambda text, v, l: None
    final = LP.Engine(m.stages()).run_line({"id": "z", "text": "hook it up to a PC monitor", "lang": "en"})
    assert [c[2] for c in m.calls if c[0] == "generate"] == ["overrun", "good"]


def test_one_line_stage_failure_rejects_that_line_and_the_others_go_on(tmp_path):
    m = Mock(tmp_path, {})
    good_sync = m.sync
    def sync(v, l):
        if l["id"] == "broken":
            raise RuntimeError("sync crashed")
        return good_sync(v, l)
    m.sync = sync
    out = LP.Engine(m.stages()).run_lines([{"id": "broken", "text": "a PC monitor", "lang": "en"},
                                           {"id": "restored", "text": "a PC monitor", "lang": "en"}])
    assert isinstance(out["broken"], LP.Rejected) and "sync crashed" in out["broken"].reason
    assert out["restored"].kind == "accepted"


def test_a_failed_tail_repair_without_audio_is_no_take_not_the_current_folder(tmp_path):
    m = Mock(tmp_path, {"1": "truncated", "2": "good"})
    m.repair_tail = lambda g, v, l: {"audio": "", "spoken_text": None, "error": "teacher failed"}
    seen = []
    real_verify = m.verify
    def verify(g, l):
        if not g.get("audio") or not Path(g["audio"]).is_file():
            seen.append(g.get("error"))
            return {"ok": False, "cause": "no_take", "remedy": "new_seed"}
        return real_verify(g, l)
    m.verify = verify
    final = LP.Engine(m.stages()).run_line({"id": "z", "text": "hook it up to a PC monitor", "lang": "en"})
    assert seen == ["teacher failed"] and final.kind == "accepted"


def test_a_local_sync_failure_gets_another_take_whose_groups_the_sync_may_use(tmp_path):
    final, m, r = run(tmp_path, {"local": 1})
    gens = [c for c in m.calls if c[0] == "generate"]
    syncs = [c for c in m.calls if c[0] == "sync"]
    assert len(gens) == 2 and syncs[0][1] == () and len(syncs[1][1]) == 1
    assert final.payload["local"]["decision"] == "ok"


def test_a_local_sync_failure_of_a_too_long_text_cuts_the_text(tmp_path):
    final, m, _ = run(tmp_path, {"local": 1, "local_remedy": "shorten_text", "short1": "good"})
    assert ("shortened",) in m.calls and "translation_shortened" in [s for s, _ in final.chain]


def test_after_a_text_cut_every_later_check_judges_the_cut_text(tmp_path):


    final, m, _ = run(tmp_path, {"local": 1, "local_remedy": "shorten_text", "short1": "good"}, text="hook it up to a PC screen")
    assert m.accept_lines[0]["text"] == "hook it up to a PC screen"
    assert m.accept_lines[-1]["text"] == "hook it up to a PC monitor" and final.payload["text"] == "hook it up to a PC monitor"


def test_a_pure_shorten_stage_is_enough_the_engine_sets_the_cut_text_itself(tmp_path):
    class Pure(Mock):
        def shorten(self, text, verdict, line):
            self.calls.append(("shorten", text)); self.calls.append(("shortened",))
            return text.rsplit(" ", 1)[0] + " monitor"
    m = Pure(str(tmp_path), {"local": 1, "local_remedy": "shorten_text", "short1": "good"})
    line = {"id": "z1", "text": "hook it up to a PC screen", "lang": "en"}
    final = LP.Engine(m.stages()).run_line(line)
    assert m.accept_lines[-1]["text"] == "hook it up to a PC monitor" and line["text"] == "hook it up to a PC screen"


def test_a_line_that_never_syncs_is_refused_with_its_best_candidate_for_the_preview(tmp_path):
    with pytest.raises(LP.Rejected) as e:
        run(tmp_path, {"local": 9})
    assert e.value.candidate and e.value.candidate["audio"]


def test_a_timing_failure_regenerates_with_the_elastic_score_as_reference(tmp_path):

    final, m, r = run_scored(tmp_path, {"local": 1, "local_remedy": "elastic_score"})
    assert m.refs[0] == ("original.wav", None) and "score-z1-v1" in m.refs[1][0]
    assert m.refs[1][1] == "hook it up to a PC monitor" and m.scores[0][0] and final.kind == "accepted"
    assert any(h.get("score") for h in final.payload["history"])


def test_a_failed_score_gate_retries_with_a_plain_new_seed(tmp_path):
    final, m, _ = run_scored(tmp_path, {"local": 1, "local_remedy": "elastic_score", "gate": "failed"})
    assert len(m.scores) == 1 and m.refs[1] == ("original.wav", None) and final.kind == "accepted"


def test_no_elastic_score_from_a_take_whose_wording_failed(tmp_path):

    final, m, _ = run_scored(tmp_path, {"local": 1, "local_remedy": "elastic_score", "transcript": {0: "rejected"}})
    assert m.scores == [] and m.refs[1] == ("original.wav", None)


def test_at_most_max_scores_per_line_and_never_without_an_attempt_left(tmp_path):
    with pytest.raises(LP.Rejected):
        run_scored(tmp_path, {"local": 9, "local_remedy": "elastic_score"}, max_attempts=5)
    m = Mock(tmp_path, {"local": 9, "local_remedy": "elastic_score"})
    with pytest.raises(LP.Rejected):
        LP.Engine({**m.stages(), "score": m.score}, max_attempts=2).run_line({"id": "z2", "text": "a b", "lang": "en", "reference": "o.wav"})
    assert len(m.scores) == 1


def test_without_a_partitur_stage_the_cure_is_a_new_seed(tmp_path):
    final, m, _ = run(tmp_path, {"local": 1, "local_remedy": "elastic_score"})
    assert final.kind == "accepted" and len([c for c in m.calls if c[0] == "generate"]) == 2


def test_the_second_score_sees_the_groups_of_the_first(tmp_path):

    final, m, _ = run_scored(tmp_path, {"local": 2, "local_remedy": "elastic_score"})
    assert len(m.scores) == 2 and "score_groups" not in m.lines_seen[0] and m.lines_seen[1]["score_groups"] == [[0.1, 2.0]]


def test_the_engine_itself_refuses_a_score_without_a_passed_gate(tmp_path):
    final, m, _ = run_scored(tmp_path, {"local": 1, "local_remedy": "elastic_score", "gate": "without"})
    assert len(m.scores) == 1 and m.refs[1] == ("original.wav", None) and final.kind == "accepted"


def test_a_text_cut_drops_the_score_of_the_long_text(tmp_path):

    script = {"local": 2, "local_remedy": "elastic_score", "short1": "good"}
    m = Mock(tmp_path, script)
    calls = {"n": 0}
    def local_sync(synced, error_map, line):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"ok": False, "decision": "failed", "remedy": "elastic_score"}
        if calls["n"] == 2:
            return {"ok": False, "decision": "failed", "remedy": "shorten_text"}
        return {"ok": True, "decision": "ok"}
    stages = {**m.stages(), "local_sync": local_sync, "score": m.score}
    line = {"id": "z1", "text": "hook it up to a PC monitor", "lang": "en", "reference": "original.wav"}
    final = LP.Engine(stages, max_attempts=3).run_line(line)
    assert "score" in m.refs[1][0] and m.refs[-1] == ("original.wav", None) and final.kind == "accepted"


def test_voice_identity_after_a_score_is_measured_against_the_roles_reference(tmp_path):


    final, m, _ = run_scored(tmp_path, {"local": 1, "local_remedy": "elastic_score"})
    after = m.accept_lines[-1]
    assert "score-z1-v1" in after["reference"] and after["voice_reference"] == "original.wav"


def test_a_score_take_with_a_voice_conflict_never_displaces_the_earlier_take(tmp_path):

    with pytest.raises(LP.Rejected) as e:
        run_scored(tmp_path, {"local": 1, "local_remedy": "elastic_score", "conflict": True})
    cand = e.value.candidate
    assert e.value.hold and "score" not in Path(cand["audio"]).name and cand["rank"] == 0.0
    alt = cand["alternatives"]
    assert len(alt) == 1 and alt[0]["conflicts"] == ["voice"] and alt[0]["rank"] == 2.0


def test_a_drifting_score_take_gets_a_time_contract_under_the_roles_reference(tmp_path):

    final, m, _ = run_scored(tmp_path, {"local": 1, "local_remedy": "elastic_score", "conflict": True,
                                        "conflict_remedy": "voice_timing_contract"}, max_attempts=4, contract=True)
    assert final.kind == "accepted"
    assert len(m.contract_calls) == 1 and m.contract_calls[0][0]
    assert m.refs[-1][0] == "original.wav" and m.contracts[-1] and "contract-" in m.contracts[-1]
    assert "score" in str(m.refs[-2][0]) and m.contracts[-2] is None
    assert any(h.get("timing_contract") for h in final.payload["history"])


@pytest.mark.parametrize("max_attempts", [3, 4])
def test_a_failed_contract_take_leaves_the_line_with_the_person_never_worse(tmp_path, max_attempts):


    with pytest.raises(LP.Rejected) as e:
        run_scored(tmp_path, {"local": 1, "local_mismatch": (2,), "local_remedy": "elastic_score", "conflict": True,
                              "conflict_remedy": "voice_timing_contract"}, max_attempts=max_attempts, contract=True)
    assert e.value.hold and "timing contract" in e.value.reason
    alt = e.value.candidate["alternatives"]
    assert [a.get("conflicts") for a in alt][0] == ["voice"] and alt[-1]["timing_contract"] and alt[-1]["audio"]
    assert "score" not in str(e.value.candidate["audio"])


def test_without_the_contract_stage_a_voice_conflict_goes_to_a_person(tmp_path):
    with pytest.raises(LP.Rejected) as e:
        run_scored(tmp_path, {"local": 1, "local_remedy": "elastic_score", "conflict": True,
                              "conflict_remedy": "voice_timing_contract"}, max_attempts=4)
    assert e.value.hold and e.value.candidate["alternatives"]


def test_host_may_not_skip_review_or_pass_an_incomplete_batch(tmp_path):
    line = {"id": "line1", "text": "A test line", "lang": "en"}
    mock = Mock(tmp_path, {})
    stages = mock.stages()
    with pytest.raises(ValueError, match="duplicate line"):
        LP.Engine(stages).run_lines([line, line])
    with pytest.raises(ValueError, match="incomplete stage batch"):
        LP.Engine({**stages, "generate_batch": lambda items: []}).run_line(line)
    stages["wording"] = lambda *args: {"ok": False}
    stages["accept"] = lambda *args: {"ok": True}
    with pytest.raises(LP.Rejected, match="contradicts"):
        LP.Engine(stages).run_line(line)
