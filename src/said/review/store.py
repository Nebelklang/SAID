"""Append-only observations over existing candidates, without release authority."""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from said.core.jobs import project_lock

from .audio import _read_audio_identity, read_audio
from .files import read_stable_bytes
from .importer import file_ref, import_cases, reveal_key

CHOICES = ("A", "B", "equal", "neither", "unsure")
LABELS = ("O", "A", "B")


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("utf-8")


def defaults(case: dict) -> dict:
    return {"window": case["window"] or [0, 1], "context_s": 0.25, "scope": "window" if case["window"] else "line", "loop": False,
            "level_mode": "native", "gains_db": {k: 0 for k in LABELS}, "note": ""}


def _frame_from_seconds(seconds: float, rate: int) -> int:
    scaled = seconds * rate
    nearest = round(scaled)
    # A canonical frame time can multiply back to just below its integer.
    return nearest if seconds == nearest / rate else int(scaled)


class ReviewStore:
    def __init__(self, roots: list[Path], *, output: Path | None = None, path_guard=None):
        imported = [c for root in dict.fromkeys(map(Path, roots)) for c in import_cases(root, path_guard=path_guard)]
        self.cases = {c["id"]: c for c in imported}
        if len(self.cases) != len(imported):
            raise ValueError("Duplicate comparison identity")
        if not self.cases:
            raise ValueError("No listening comparisons found")
        self._typed_cases = {}
        self.take_evidence_paths = {
            path.relative_to(case["root"])
            for case in imported if "take_evidence" in case
            for path, _, _ in case["take_evidence"][0]
        }
        for case in imported:
            candidates = case["evidence"].get("candidates", {})
            pins = {label: [entry["finding_pins"] for entry in candidate["evidence"] if "finding_pins" in entry]
                    for label, candidate in candidates.items()}
            if any(pins.values()):
                self._typed_cases[case["id"]] = {
                    case["sources"][label] for label, entries in pins.items()
                    if any("file_sha256" in entry for entry in entries)
                }
        self.output = output.resolve() if output else None
        self.path_guard = path_guard
        self.lock = threading.RLock()
        self._recent_audio = (None, {})

    def directory(self, case: dict) -> Path:
        # A separate namespace also prevents equal folder basenames mixing roots.
        if self.output:
            return self.output / hashlib.sha256(str(case["root"]).encode()).hexdigest()[:12] / "_observations"
        path = case["root"] / "_observations"
        return self.path_guard(path) if self.path_guard else path

    def events(self) -> tuple[list[dict], list[str]]:
        rows, warnings = [], []
        cases_by_root = {case["root"]: case for case in self.cases.values()}
        for directory in sorted({self.directory(case) for case in cases_by_root.values()}):
            if not directory.exists():
                continue
            for path in sorted(directory.glob("*.json")):
                try:
                    if self.path_guard:
                        self.path_guard(path)
                    row = json.loads(read_stable_bytes(path, limit=1024 * 1024))
                    if (not isinstance(row, dict) or row.get("schema") != "said.listening-observation.v1" or
                            not all(isinstance(row.get(k), str) for k in ("timestamp", "id", "case_id", "version")) or
                            row.get("kind") not in ("progress", "play", "decision") or
                            not isinstance(row.get("binding"), dict)):
                        raise ValueError("Invalid observation schema")
                    if row["case_id"] not in self.cases:
                        continue
                    self.validate_settings(self.cases[row["case_id"]], row.get("settings"))
                    if row["kind"] == "decision" and row.get("choice") not in CHOICES:
                        raise ValueError("Invalid stored choice")
                    if row["kind"] == "play" and not isinstance(row.get("playback"), dict):
                        raise ValueError("Invalid stored playback")
                    rows.append(row)
                except (ValueError, OSError, TypeError, KeyError):
                    # State is visible before a blind decision. Even a damaged
                    # event filename or its output directory can reveal a method.
                    warnings.append("Unreadable observation; stored history may be incomplete")
        return sorted(rows, key=lambda x: (x["timestamp"], x["id"])), warnings

    def queue_decisions(self, rows: list[dict], targets: set[str]) -> dict:
        """Verify at most one snapshot per requested comparison with a prior decision."""
        versions, decisions = {}, {}
        for row in rows:
            if row["kind"] != "decision" or row["case_id"] not in targets:
                continue
            key = row["case_id"]
            if key not in versions:
                snap = self.snapshot(self.cases[key])
                versions[key] = None if snap["warnings"] else snap["version"]
            if versions[key] == row["version"]:
                decisions[key] = row
        return decisions

    def snapshot(self, case: dict) -> dict:
        return self._inspect(case)[0]

    def _inspect(self, case: dict, *, playback_label=None, evidence_hashes=None) -> tuple[dict, bytes | None]:
        if "mix_preview" in case:
            return self._inspect_preview(case, playback_label)
        identities, warnings = {}, list(case.get("import_warnings", []))
        loaded = {}
        raw_sources = self._typed_cases.get(case["id"], ()) if evidence_hashes is not None else ()
        payload = None
        recent_case, previous = self._recent_audio
        if recent_case != case["id"]:
            previous = {}
        verified = {}

        def read_candidate(path, *, include_payload=False):
            pinned = path in raw_sources
            if include_payload:
                identity, wav = read_audio(path, include_file_sha256=pinned)
                byte_digest = identity.pop("file_sha256", None)
            else:
                verified[path] = _read_audio_identity(path, previous.get(path))
                byte_digest, identity = verified[path]
                identity, wav = identity.copy(), None
            if pinned:
                # The raw WAV pin belongs to QA evidence. A listening
                # decision binds decoded samples, layout and declared inputs.
                evidence_hashes[path] = byte_digest
            return identity, wav

        for label, path in case["files"].items():
            try:
                if self.path_guard:
                    self.path_guard(path)
                identity, wav = read_candidate(path, include_payload=label == playback_label)
                identities[label] = loaded[path] = identity
                if label == playback_label:
                    payload = wav
                del wav
            except (OSError, ValueError, RuntimeError):
                identities[label] = {"path": str(path.resolve()), "missing_or_invalid": True}
                warnings.append(label + ": Audio file is missing or unreadable")
        refs = []
        for ref in case["refs"]:
            try:
                if self.path_guard:
                    self.path_guard(Path(ref["path"]))
                current = file_ref(Path(ref["path"]))
                refs.append(current)
                if current != ref:
                    warnings.append("Artifact changed; restart import: " + ref["path"])
            except (OSError, ValueError):
                refs.append({"path": ref["path"], "missing": True})
                warnings.append("Artifact missing: " + ref["path"])
        sources = {}
        for label, path in case["sources"].items():
            try:
                if self.path_guard:
                    self.path_guard(path)
                if path in loaded:
                    sources[label] = loaded[path]
                else:
                    sources[label], _ = read_candidate(path)
                source, copy = sources[label], identities[label]
                source_mask, copy_mask = source.get("channel_mask"), copy.get("channel_mask")
                if source["sha256"] != copy.get("sha256"):
                    warnings.append(label + ": Listening copy no longer matches manifest source")
                elif source_mask and copy_mask and source_mask != copy_mask:
                    warnings.append(label + ": Listening copy speaker layout differs from manifest source")
            except (OSError, ValueError, RuntimeError):
                sources[label] = {"path": str(path.resolve()), "missing": True}
                warnings.append(label + ": Manifest source is missing or unreadable")
        binding = {"case_id": case["id"], "audio": identities, "sources": sources, "artifacts": refs,
                   "problem_window": case["window"], "mapping": {k: str(v.resolve()) for k, v in case["files"].items()}}
        if playback_label is None:
            # Keep metadata for one case. A concurrent snapshot can replace
            # this hint, but reuse always requires hashing a new stable read.
            self._recent_audio = case["id"], verified
        return {**binding, "version": hashlib.sha256(canonical(binding)).hexdigest(), "warnings": warnings}, payload

    def _inspect_preview(self, case, playback_label):
        from .mix import inspect_preview

        audio, warnings, payload = {}, [], None
        spec = case["mix_preview"]
        expected, = case["refs"]
        try:
            path = Path(expected["path"])
            if self.path_guard:
                self.path_guard(path)
            if file_ref(path) != expected:
                raise ValueError("Mix preview declaration changed")
            audio, payload = inspect_preview(spec, playback_label=playback_label, path_guard=self.path_guard)
            if file_ref(path) != expected:
                raise ValueError("Mix preview declaration changed")
        except (OSError, ValueError, RuntimeError):
            audio, payload = {}, None
            warnings.append("Mix preview inputs are missing, changed, or fail the protected mix check")
        binding = {"case_id": case["id"], "audio": audio, "artifacts": [expected],
                   "mix_preview": {key: spec[key] for key in ("occurrence_id", "window_frames")}}
        return {**binding, "version": hashlib.sha256(canonical(binding)).hexdigest(), "warnings": warnings}, payload

    def state(self) -> dict:
        with self.lock:
            rows, warnings = self.events()
            selected = next((r["case_id"] for r in reversed(rows) if r["case_id"] in self.cases), next(iter(self.cases)))
            return {"cases": [{"id": c["id"], "title": c["title"], "blind": c["blind"]} for c in self.cases.values()],
                    "selected": selected, "warnings": warnings}

    def _visible_evidence(self, case, snap, evidence_hashes):
        evidence = case["evidence"]
        if case["id"] not in self._typed_cases:
            return evidence
        refs = {ref["path"]: ref.get("sha256") for ref in snap["artifacts"]}
        candidates = {}
        for label, candidate in evidence["candidates"].items():
            current = snap["sources"][label]
            copy = snap["audio"][label]
            file_sha256 = evidence_hashes.get(case["sources"][label])
            entries = []
            for entry in candidate["evidence"]:
                row = dict(entry)
                pins = row.pop("finding_pins", None)
                if pins:
                    ref = row["reference"]
                    if (refs.get(ref["path"]) != ref["sha256"] or current.get("sha256") != pins["pcm_sha256"]
                            or copy.get("sha256") != pins["pcm_sha256"]
                            or (current.get("channel_mask") and copy.get("channel_mask")
                                and current["channel_mask"] != copy["channel_mask"])):
                        del row["findings"]
                        row["findings_stale"] = True
                    elif "file_sha256" in pins and pins["file_sha256"] != file_sha256:
                        findings = {key: value for key, value in row.pop("findings").items() if key != "pronunciation"}
                        if findings:
                            row["findings"] = findings
                        row["findings_stale"] = True
                entries.append(row)
            candidates[label] = {**candidate, "evidence": entries}
        return {**evidence, "candidates": candidates}

    def view(self, ident: str) -> dict:
        with self.lock:
            case = self.cases[ident]
            evidence_hashes = {}
            snap, _ = self._inspect(case, evidence_hashes=evidence_hashes)
            rows, warnings = self.events()
            history = [r for r in rows if r["case_id"] == ident and r["kind"] == "decision"]
            current = [r for r in rows if r["case_id"] == ident and r["version"] == snap["version"]]
            decision = next((r for r in reversed(current) if r["kind"] == "decision"), None)
            settings = current[-1]["settings"] if current else defaults(case)
            result = {"id": ident, "line": case["line"], "title": case["title"], "blind": case["blind"],
                      "question": case["question"], "version": snap["version"], "settings": settings,
                      "warnings": [*snap["warnings"], *warnings], "blocked": bool(snap["warnings"]), "decided": decision is not None,
                      "history": [{"timestamp": r["timestamp"], "choice": r["choice"], "current": r["version"] == snap["version"]}
                                  for r in history]}
            if case.get("playback_only"):
                result["playback_only"] = True
            if "mix_preview" in case:
                result["mix_preview"] = snap["mix_preview"]
                if not snap["warnings"]:
                    rate = snap["audio"]["O"]["sample_rate"]
                    result["settings"] = {**defaults(case), "scope": "window", "context_s": 0,
                                          "window": [frame / rate for frame in snap["mix_preview"]["window_frames"]]}
            if history and not decision:
                result["warnings"].append("Earlier decision does not apply to this audio or artifact version")
            if not case["blind"] or decision:
                evidence = self._visible_evidence(case, snap, evidence_hashes)
                if "take_evidence" in case:
                    from . import take_evidence

                    bound = ({"status": "unverified"} if snap["warnings"] else
                             take_evidence.current(case["take_evidence"], path_guard=self.path_guard))
                    evidence = {**evidence, "take_occurrence": bound}
                result.update(audio=snap["audio"], evidence=evidence, names=case["names"],
                              history=[{**r, "current": r["version"] == snap["version"]} for r in history])
                if ident in self._typed_cases or "take_evidence" in case:
                    result["evidence_revision"] = hashlib.sha256(canonical(evidence)).hexdigest()
                if case["blind"]:
                    result["key"] = reveal_key(case, path_guard=self.path_guard)
            elif self.path_guard:
                result["warnings"] = ["Listening materials need attention"] if result["warnings"] else []
            return result

    def validate_settings(self, case: dict, settings: dict) -> dict:
        if not isinstance(settings, dict) or set(settings) != set(defaults(case)):
            raise ValueError("Incomplete playback settings")
        window = settings["window"]
        if (not isinstance(window, list) or len(window) != 2 or
                any(type(x) not in (int, float) or not math.isfinite(x) for x in window) or
                not 0 <= window[0] < window[1] <= 3600):
            raise ValueError("Window requires 0 <= start < end <= 3600 seconds")
        if type(settings["context_s"]) not in (int, float) or not 0 <= settings["context_s"] <= 10:
            raise ValueError("Context must be between 0 and 10 seconds")
        if settings["scope"] not in ("window", "line") or type(settings["loop"]) is not bool:
            raise ValueError("Invalid playback mode")
        if (settings["level_mode"] not in ("native", "manual") or not isinstance(settings["gains_db"], dict) or
                set(settings["gains_db"]) != set(LABELS)):
            raise ValueError("Invalid level mode")
        if any(type(x) not in (float, int) or not math.isfinite(x) or not -30 <= x <= 0 for x in settings["gains_db"].values()):
            raise ValueError("Gain must be between -30 and 0 dB (attenuation only)")
        if settings["level_mode"] == "native" and any(settings["gains_db"].values()):
            raise ValueError("Native level requires 0 dB")
        if not isinstance(settings["note"], str) or len(settings["note"]) > 2000:
            raise ValueError("Observation is too long")
        return settings

    def export(self) -> dict:
        """Export durable private evidence, including paths and blind bindings.

        This explicit local API is intentionally separate from browser state.
        It does not read key documents or create release approvals.
        """
        with self.lock:
            rows, warnings = self.events()
            return {"schema": "said.listening-export.v1", "events": rows, "warnings": warnings}

    def append(self, ident: str, payload: dict, *, provenance=None, persist=True, include_view=True) -> dict:
        if "mix_preview" in self.cases[ident]:
            persist = False
        if persist:
            with project_lock(self.directory(self.cases[ident]).parent, "listening-observation"):
                return self._action(ident, payload, provenance=provenance, persist=True, include_view=include_view)
        if payload.get("kind") != "play":
            raise ValueError("Only playback can be previewed")
        return self._action(ident, payload, provenance=None, persist=False, include_view=include_view)

    def _action(self, ident: str, payload: dict, *, provenance, persist, include_view) -> dict:
        with self.lock:
            if not isinstance(payload, dict):
                raise ValueError("Action must be an object")
            case = self.cases[ident]
            snap = self.snapshot(case)
            if payload.get("version") != snap["version"]:
                raise ValueError("Audio or artifact replaced; reload comparison")
            if snap["warnings"]:
                raise ValueError("Resolve input or artifact errors first")
            kind = payload.get("kind")
            if kind not in ("progress", "play", "decision"):
                raise ValueError("Unknown action")
            settings = self.validate_settings(case, payload["settings"])
            exact_window = "window_frames" in payload
            if exact_window and (kind != "play" or not case.get("playback_only") or "mix_preview" in case):
                raise ValueError("An exact frame window is only available for original playback")
            if kind == "decision":
                if case.get("playback_only"):
                    raise ValueError("An original playback case cannot record a comparison decision")
                if payload.get("choice") not in CHOICES:
                    raise ValueError("Invalid choice")
            row = {"schema": "said.listening-observation.v1", "id": uuid.uuid4().hex,
                   "timestamp": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                   "kind": kind, "case_id": ident, "version": snap["version"], "binding": snap,
                   "settings": settings}
            if provenance:
                row["provenance"] = dict(provenance)
            if kind == "play":
                label = payload.get("label")
                if label not in LABELS or label not in snap["audio"]:
                    raise ValueError("Invalid listening source")
                audio = snap["audio"][label]
                rate, duration = audio["sample_rate"], audio["duration_s"]
                if exact_window:
                    window = payload["window_frames"]
                    if (settings["scope"] != "window" or settings["context_s"]
                            or not isinstance(window, list) or len(window) != 2
                            or any(type(frame) is not int for frame in window)
                            or not 0 <= window[0] < window[1] <= audio["frames"]):
                        raise ValueError("Exact playback requires a valid frame window with zero context")
                    start_frame, end_frame = window
                    start, end = start_frame / rate, end_frame / rate
                    row["settings"] = self.validate_settings(case, {**settings, "window": [start, end]})
                else:
                    start, end = ([0, duration] if settings["scope"] == "line" else
                                  [max(0, settings["window"][0] - settings["context_s"]),
                                   min(duration, settings["window"][1] + settings["context_s"])])
                    if end <= start:
                        raise ValueError("Window is outside this candidate")
                    start_frame = _frame_from_seconds(start, rate)
                    end_frame = audio["frames"] if end == duration else _frame_from_seconds(end, rate)
                    if ("mix_preview" in case and settings["scope"] == "window" and not settings["context_s"]
                            and settings["window"] == [frame / rate for frame in snap["mix_preview"]["window_frames"]]):
                        start_frame, end_frame = snap["mix_preview"]["window_frames"]
                if end_frame <= start_frame:
                    raise ValueError("Window must contain at least one sample")
                row["playback"] = {"label": label, "start_frame": start_frame, "end_frame": end_frame,
                                   "start_s": start_frame / rate, "end_s": end_frame / rate,
                                   "gain_db": settings["gains_db"][label], "speed": 1,
                                   "loop": settings["loop"], "scope": settings["scope"],
                                   "level_mode": settings["level_mode"]}
            if kind == "decision":
                rows, _ = self.events()
                row["choice"] = payload["choice"]
                row["listening_order"] = [{"event_id": r["id"], "timestamp": r["timestamp"], **r["playback"]}
                                          for r in rows if r["case_id"] == ident and
                                          r["version"] == snap["version"] and r["kind"] == "play"]
                row["authority"] = "human-listening-observation; no automatic release or source mutation"
            if persist:
                directory = self.directory(case)
                directory.mkdir(parents=True, exist_ok=True)
                path = directory / (row["timestamp"].replace(":", "-") + "-" + row["id"] + ".json")
                with path.open("xb") as stream:
                    stream.write(canonical(row))
                    stream.flush()
                    os.fsync(stream.fileno())
            playback = row.get("playback")
            if playback and case["blind"]:
                # The durable event keeps source-grid evidence. The browser
                # needs only seconds, never frame counts or source-rate hints.
                playback = {k: v for k, v in playback.items() if k not in ("start_frame", "end_frame")}
                playback.update(start_s=start, end_s=end)
            result = {"event_id": row["id"] if persist else None, "playback": playback}
            if include_view:
                result["view"] = self.view(ident)
            return result

    def audio(self, ident: str, label: str, version: str) -> bytes:
        with self.lock:
            case = self.cases[ident]
            if label not in case["files"]:
                raise ValueError("Unknown source")
            snap, payload = self._inspect(case, playback_label=label)
            if version != snap["version"] or snap["warnings"] or payload is None:
                raise ValueError("Audio or artifact binding changed; reload comparison")
            return payload
