"""Bind host-provided dialogue stages to verified inputs and bounded repair attempts."""
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path


KINDS = ("translated", "pronounced", "generated", "verified", "synchronized", "accepted")
MANDATORY_STAGES = ("pronunciation_contract", "generation", "ending_review", "lip_sync", "recheck", "error_map",
                    "transcript_check", "local_sync", "acceptance")
FINAL_BOUND = ("recheck", "error_map", "transcript_check", "local_sync", "acceptance")
POST_SYNC_CURES = ("more_candidates", "shorten_text", "human_review", "elastic_score", "voice_timing_contract")
CONTRACT_FIELDS = ("timing_contract", "timing_contract_frames")
_SEAL = object()


def audio_sha(path):
    p = Path(path) if path else None
    return hashlib.sha256(p.read_bytes()).hexdigest() if p and p.is_file() else None


def _digest(payload, parent):
    def norm(v):
        if isinstance(v, Path) or (isinstance(v, str) and len(v) < 400 and Path(v).suffix.lower() in (".wav", ".flac") and Path(v).is_file()):
            p = Path(v)
            return {"file": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
        if isinstance(v, dict):
            return {k: norm(x) for k, x in sorted(v.items())}
        if isinstance(v, (list, tuple)):
            return [norm(x) for x in v]
        return v
    blob = json.dumps({"p": norm(payload), "parent": parent}, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Artifact:
    kind: str
    line_id: str
    payload: dict
    input_hash: str
    output_hash: str
    chain: tuple = field(default=())
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if self._seal is not _SEAL:
            raise TypeError("artifacts are created by the engine only")


class Rejected(Exception):
    """A line that is not released.  hold=True: not a confirmed error but an open question (recognisers disagree, sync within the
    measurement uncertainty) - no automatic release and no blind new take, a human decides."""
    def __init__(self, line_id, reason, history, candidate=None, hold=False):
        super().__init__(f"{line_id}: {reason}")
        self.line_id, self.reason, self.history, self.candidate, self.hold = line_id, reason, history, candidate, hold


def _make(kind, line_id, payload, parent, stage):
    parent_hash = parent.output_hash if parent is not None else ""
    out = _digest(payload, parent_hash)
    chain = (parent.chain if parent is not None else ()) + ((stage, out),)
    return Artifact(kind, line_id, dict(payload), parent_hash, out, chain, _SEAL)


def _expect(art, kind):
    if not isinstance(art, Artifact) or art.kind != kind:
        raise TypeError(f"stage needs a sealed '{kind}' artifact, got {getattr(art, 'kind', type(art).__name__)}")


class Engine:
    REQUIRED = ("pronounce", "generate", "verify", "repair_tail", "shorten", "sync", "recheck", "error_map", "wording", "local_sync", "accept")

    def __init__(self, stages, max_attempts=3, max_text_cuts=1, max_scores=2):
        missing = [s for s in self.REQUIRED if s not in stages]
        if missing:
            raise ValueError(f"stage implementations missing: {missing} - a production path may not leave a stage out")
        self.s, self.max_attempts, self.max_text_cuts, self.max_scores = stages, max_attempts, max_text_cuts, max_scores


    def _pronounce(self, translated, line):
        _expect(translated, "translated")
        r = self.s["pronounce"](translated.payload["text"], line.get("lang"), line)
        if not r.get("spoken_text"):
            raise ValueError("pronunciation contract returned no control text")
        return _make("pronounced", translated.line_id, {**r, "text": translated.payload["text"]}, translated, "pronunciation_contract")

    def _verify(self, generated, line):
        _expect(generated, "generated")
        v = self.s["verify"](generated.payload, line)
        return v

    def _batch(self, name, items):
        """Run a stage over many lines in one call when a batch implementation exists (one model load per round)."""
        if f"{name}_batch" in self.s:
            results = list(self.s[f"{name}_batch"](items))
            if len(results) != len(items):
                raise ValueError("incomplete stage batch")
            return results
        return [self.s[name](*it) for it in items]

    def run_line(self, line):
        """line: {"id", "text", "lang", ...}.  Returns the 'accepted' artifact or raises Rejected (fail-closed)."""
        out = self.run_lines([line])[line["id"]]
        if isinstance(out, Rejected):
            raise out
        return out

    def _cure(self, i, x, v, nxt, result, pending_repair, after_sync=False):
        """Route a failed verdict to its cure; returns nothing, fills nxt/pending_repair/result."""
        cure = v.get("remedy")
        contract_take = bool(x["line"].get("timing_contract"))
        x["line"] = {k: val for k, val in x["line"].items() if k not in CONTRACT_FIELDS}
        if contract_take:
            audio = v.get("audio") or (x.get("generated").payload.get("audio") if x.get("generated") else None)
            x.setdefault("alternatives", []).append({"audio": audio, "rank": (v.get("acceptance") or {}).get("rank"), "timing_contract": True,
                                                     "reason": v.get("reason") or (v.get("acceptance") or {}).get("reason") or v.get("cause")})
            result[i] = Rejected(i, f"human review: conflict:voice, timing contract failed ({v.get('cause')})", x["history"],
                                 candidate=self._candidate(x), hold=True)
            return
        if cure == "voice_timing_contract":
            if after_sync and x["attempt"] < self.max_attempts and self._contract(i, x, v):
                x["attempt"] += 1; nxt.append(i); return
            cure = "human_review"
        if cure == "human_review":
            result[i] = Rejected(i, f"human review: {v.get('cause')}", x["history"], candidate=self._candidate(x), hold=True); return
        if cure == "free_final_word" and not after_sync:
            pending_repair.append(i); return
        if cure == "shorten_text" and x["cuts"] < self.max_text_cuts and (new_text := self.s["shorten"](x["translated"].payload["text"], v, x["line"])):
            x["cuts"] += 1
            x["translated"] = _make("translated", i, {"text": new_text, "shortened": True}, x["translated"], "translation_shortened")
            x["line0"] = {**x["line0"], "text": new_text}
            x["line"], x["scores"], x["score_tries"] = x["line0"], 0, 0
            x["pronounced"] = self._pronounce(x["translated"], x["line"])
            x["attempt"], x["passed"] = 1, []
            nxt.append(i); return
        if cure == "elastic_score" and after_sync and x["attempt"] < self.max_attempts:
            self._score(i, x, v)
        x["attempt"] += 1
        if x["attempt"] > self.max_attempts:
            result[i] = Rejected(i, f"no take passed after {self.max_attempts} attempts (last cause {v.get('cause')})", x["history"],
                                 candidate=self._candidate(x))
        else:
            nxt.append(i)

    def _contract(self, i, x, v):
        """Cure 'voice_timing_contract' (a score take keeps its timing but drifts from the role's voice): the RAW take's
        q0 becomes a time contract, the next attempt draws q1-q9 again under the UNCHANGED role reference.  Once per line; the new
        take goes through every check, the earlier take stays the fallback."""
        if "timing_contract" not in self.s or x.get("contract_tries", 0) >= 1 or not v.get("raw"):
            return False
        x["contract_tries"] = x.get("contract_tries", 0) + 1
        try:
            c = self.s["timing_contract"](v, x["line"], x["attempt"]) or {}
            ok = bool(c.get("teacher")) and Path(c["teacher"]).is_file() and int(c.get("frames") or 0) > 0
        except Exception as e:
            ok, c = False, {"error": f"{type(e).__name__}: {e}"}
        x["history"].append({"attempt": x["attempt"], "timing_contract": {k: c.get(k) for k in ("teacher", "frames", "source", "error")}})
        if not ok:
            return False
        role = x["line"].get("voice_reference") or x["line0"]["reference"]
        x["line"] = {**x["line"], "reference": role, "reference_text": x["line0"].get("reference_text"), "timing_contract": c["teacher"],
                     "timing_contract_frames": int(c["frames"])}
        return True

    def _score(self, i, x, v):
        """Elastic score: only from a synced take whose strict wording passed, at most max_scores tries per
        line (a failed build or gate counts too), and only with a gate the engine itself sees as passed ('ok' or 'uncertain').  The
        reference text is the text the take speaks.  Without a new score the next attempt keeps the reference it has."""
        if "score" not in self.s or x.get("score_tries", 0) >= self.max_scores or v.get("transcript") != "passed" or not v.get("audio"):
            return
        x["score_tries"] = x.get("score_tries", 0) + 1
        try:
            ref = self.s["score"](v, x["line"], x["attempt"], x["translated"].payload["text"]) or {}
            gate = (ref.get("gate") or {}).get("decision")
            ok = bool(ref.get("file")) and gate in ("ok", "uncertain") and Path(ref["file"]).is_file()
            fields = dict(ref.get("line_fields") or {}) if ok else {}
            entry = {k: ref.get(k) for k in ("file", "gate", "source", "error", "calibration")}
        except Exception as e:
            ok, gate, fields, entry = False, None, {}, {"error": f"{type(e).__name__}: {e}"}
        x["history"].append({"attempt": x["attempt"], "score": entry})
        if ok:
            x["scores"] = x.get("scores", 0) + 1
            x["line"] = {**x["line"], **fields, "reference": ref["file"], "reference_text": x["translated"].payload["text"],
                         "voice_reference": x["line"].get("voice_reference") or x["line"].get("reference")}

    def run_lines(self, lines):
        """All lines in lockstep rounds: generation and tail repair of a round are one batch; a take that passes the intermediate
        check is synced and judged in the same round, and a failure after the sync goes back into the rounds by its cause.
        Returns {id: Artifact | Rejected}."""
        lines = list(lines)
        st = {}
        for line in lines:
            if line["id"] in st:
                raise ValueError("duplicate line identifier")
            translated = _make("translated", line["id"], {"text": line["text"]}, None, "translation")
            st[line["id"]] = {"line": line, "line0": line, "translated": translated, "pronounced": self._pronounce(translated, line),
                              "attempt": 1, "cuts": 0, "history": [], "generated": None, "verdict": None, "passed": [], "best": None}
        result = {}
        open_ids = [l["id"] for l in lines]
        while open_ids:
            items = [(st[i]["pronounced"].payload, st[i]["attempt"], st[i]["line"]) for i in open_ids]
            outs = self._batch("generate", items)
            pending_repair, nxt, ready = [], [], []
            for i, r in zip(open_ids, outs):
                x = st[i]
                if r.get("spoken_text") is not None and r["spoken_text"] != x["pronounced"].payload["spoken_text"]:
                    raise ValueError("the renderer did not use the pronounced control text")
                x["generated"] = _make("generated", i, {**r, "attempt": x["attempt"]}, x["pronounced"], "generation")
                v = self._verify(x["generated"], x["line"])
                x["history"].append({"attempt": x["attempt"], "decision": v})
                x["verdict"] = v
                if v.get("ok"):
                    ready.append(i)
                else:
                    self._cure(i, x, v, nxt, result, pending_repair)
            if pending_repair:
                fixed = self._batch("repair_tail", [(st[i]["generated"].payload, st[i]["verdict"], st[i]["line"]) for i in pending_repair])
                for i, f in zip(pending_repair, fixed):
                    x = st[i]
                    x["generated"] = _make("generated", i, {**f, "attempt": x["attempt"], "repaired": "free_final_word"},
                                           x["generated"], "ending_repair")
                    v = self._verify(x["generated"], x["line"])
                    x["history"].append({"attempt": x["attempt"], "repair": "free_final_word", "decision": v})
                    x["verdict"] = v
                    if v.get("ok"):
                        ready.append(i)
                    else:
                        x["attempt"] += 1
                        if x["attempt"] > self.max_attempts:
                            result[i] = Rejected(i, f"tail repair failed (cause {v.get('cause')})", x["history"], candidate=self._candidate(x))
                        else:
                            nxt.append(i)
            for i in ready:
                x = st[i]
                try:
                    out = self._finish(x)
                except Exception as e:
                    result[i] = Rejected(i, f"stage error {type(e).__name__}: {e}", x["history"], candidate=self._candidate(x)); continue
                if isinstance(out, Artifact):
                    result[i] = out
                    continue
                x["history"].append({"attempt": x["attempt"], "after_sync": out})
                self._cure(i, x, out, nxt, result, pending_repair=[], after_sync=True)
            open_ids = [i for i in dict.fromkeys(nxt) if i not in result]
        return result

    @staticmethod
    def _candidate(x):
        """The best take (the fallback) with the takes held back for a dimension conflict as alternatives for the ear."""
        best = x.get("best")
        if best is None or not x.get("alternatives"):
            return best
        return {**best, "alternatives": list(x["alternatives"])}

    def _finish(self, x):
        """Sync, recheck, error map, strict wording, local sync, acceptance.  Returns the released artifact, or a verdict dict with a
        post-sync cure (the line goes back into the rounds)."""
        line, generated, verdict, history = x["line"], x["generated"], x["verdict"], x["history"]
        donors = [p for p in x["passed"] if p != generated.payload["audio"]]
        x["passed"].append(generated.payload["audio"])
        verified = _make("verified", line["id"], {"audio": generated.payload["audio"], "decision": verdict, "donors": donors},
                         generated, "ending_review")
        synced_payload = self.s["sync"](verified.payload, line)
        reviewed_digest = audio_sha(synced_payload.get("audio"))
        synced = _make("synchronized", line["id"], synced_payload, verified, "lip_sync")
        re = self.s["recheck"](synced.payload, line)
        rechecked = _make("synchronized", line["id"], {**synced.payload, "recheck": re}, synced, "recheck")
        em = self.s["error_map"](rechecked.payload, line)
        mapped = _make("synchronized", line["id"], {**rechecked.payload, "error_map": em}, rechecked, "error_map")
        wd = self.s["wording"](mapped.payload, line)
        worded = _make("synchronized", line["id"], {**mapped.payload, "transcript": wd}, mapped, "transcript_check")
        ls = self.s["local_sync"](worded.payload, em, line)
        localed = _make("synchronized", line["id"], {**worded.payload, "local": ls}, worded, "local_sync")
        gates = {"recheck": re, "error_map": em, "transcript": wd, "local": ls, "prior_best": x.get("best")}
        acc = self.s["accept"](localed.payload, gates, line)
        if not reviewed_digest or reviewed_digest != audio_sha(localed.payload.get("audio")):
            raise ValueError("synchronized audio changed during review")
        if acc.get("ok") and not all(item.get("ok") is True for item in (re, wd, ls)):
            raise ValueError("acceptance contradicts a required check")
        score = acc.get("rank", 0.0)
        entry = {"audio": synced_payload.get("audio"), "rank": score, "reason": acc.get("reason"), "dims": acc.get("dims")}
        if ls.get("timing_end") is not None:
            entry["timing_end"] = ls["timing_end"]
        conflicts = (acc.get("holistic") or {}).get("conflicts") or []
        if conflicts and x.get("best") is not None:
            x.setdefault("alternatives", []).append({**entry, "conflicts": list(conflicts)})
        elif x.get("best") is None or score > x["best"]["rank"]:
            x["best"] = entry
        if not acc.get("ok"):
            cure = acc.get("remedy") if acc.get("remedy") in POST_SYNC_CURES else None
            return {"ok": False, "cause": acc.get("cause") or acc.get("reason"), "remedy": cure, "acceptance": acc,
                    "recheck": re, "transcript": wd.get("decision"), "local": ls.get("decision"), "audio": synced_payload.get("audio"),
                    "raw": generated.payload.get("audio")}
        final = _make("accepted", line["id"], {"audio": localed.payload["audio"], "text": line["text"], "acceptance": acc,
                                                  "error_map": em, "transcript": wd, "local": ls, "history": history}, localed, "acceptance")
        self.check_chain(final)
        return final

    @staticmethod
    def check_chain(final):
        """A released take must descend through every mandatory stage, in order, with an unbroken hash chain."""
        _expect(final, "accepted")
        stages = [s for s, _ in final.chain]
        missing = [m for m in MANDATORY_STAGES if m not in stages]
        if missing:
            raise Rejected(final.line_id, f"chain lacks {missing}", [])
        order = [stages.index(m) for m in MANDATORY_STAGES]
        if order != sorted(order):
            raise Rejected(final.line_id, "mandatory stages out of order", [])
        return True
