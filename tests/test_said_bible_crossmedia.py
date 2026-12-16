"""Cross-media resolver tests use only the public, invented example."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from said.core import bible
from said.text import job as text

EXAMPLE = Path(__file__).parents[1] / "release/public/examples/crossmedia"
if not EXAMPLE.is_dir():
    EXAMPLE = Path(__file__).parents[1] / "examples/crossmedia"


def load(name="bible.json"):
    return json.loads((EXAMPLE / name).read_text(encoding="utf-8"))


def run(tmp_path, profile=None, transform=None):
    payload = load()
    if profile:
        payload["production"] = load("profiles.json")[profile]
    if transform:
        transform(payload)
    path = tmp_path / "job"
    text.create_job(path, EXAMPLE / "source.json", "json", "en-US", "en-GB")
    bible.install(path, payload)
    packets = {r["id"]: r["context"]["bible"] for r in text.briefing(path)["entries"]}
    return path, packets


def test_game_release_spoiler_is_background(tmp_path):
    _, packets = run(tmp_path)
    packet = packets["harbour/shadow"]
    assert "visitor-reveal" not in {e["id"] for e in packet["facts"]}
    assert {e["id"] for e in packet["later_knowledge"]} == {"visitor-reveal"}
    assert {e["id"] for e in packet["facts"]} >= {"prime-loyalty", "sea-physics", "ora-name"}
    assert packets["harbour/greeting"]["decisions"][0]["check"]["value"] == "beacon"
    assert not packet["conflicts"]


def test_series_shares_canon_and_overrides_only_localization(tmp_path):
    path, packets = run(tmp_path, "animated-series")
    packet = packets["harbour/greeting"]
    assert {e["id"] for e in packet["facts"]} >= {"prime-loyalty", "visitor-reveal"}
    assert [e["id"] for e in packet["decisions"]] == ["screen-term"]
    assert not packet["later_knowledge"]
    assert text.accept(path, {"harbour/greeting": "The signal lantern is ready."}, "editor")["accepted"]
    assert text.accept(path, {"harbour/greeting": "The beacon is ready."}, "editor")["rejected"]


@pytest.mark.parametrize("profile", ["reboot-film", "anthology-tie-in"])
def test_reboot_inherits_names_without_prime_plot(tmp_path, profile):
    _, packets = run(tmp_path, profile)
    packet = packets["harbour/greeting"]
    facts = {e["id"]: e for e in packet["facts"]}
    assert facts["reboot-name"]["value"] == "Orren"
    assert "ora-name" not in facts
    assert "prime-loyalty" not in facts and "visitor-reveal" not in facts
    assert "sea-physics" in facts
    assert [e["id"] for e in packet["decisions"]] == ["screen-term"]
    assert not packet["conflicts"]
    if profile == "anthology-tie-in":
        assert packet["query"]["lines"] == ["reef-features", "comet-anthology"]
        assert packet["query"]["franchises"] == ["brass-reef", "tin-comet"]


def test_crossover_conflict_blocks_automatic_adoption(tmp_path):
    def add_conflict(payload):
        layer = next(layer for layer in payload["layers"] if layer["layer"]["id"] == "tin-comet")
        layer["entries"] = [{"id": "comet-name", "kind": "world_fact", "category": "proper_name", "revision": 1, "status": "confirmed", "source": {"ref": "invented-second-guide", "revision": "1"}, "scope": {}, "subject": "character:ora", "predicate": "name", "value": "Orin"}]
    path, packets = run(tmp_path, "anthology-tie-in", add_conflict)
    assert packets["harbour/greeting"]["conflicts"]
    assert text.accept(path, {"harbour/greeting": "The signal lantern is ready."}, "editor")["rejected"]


def test_override_requires_exact_revision(tmp_path):
    def stale(payload):
        next(layer for layer in payload["layers"] if layer["layer"]["id"] == "reef-screen-reboot")["entries"][0]["overrides"][0]["target_revision"] = 2
    with pytest.raises(ValueError, match="target revision"):
        run(tmp_path, "reboot-film", stale)


def test_dag_cycle_and_reverse_hierarchy_are_rejected():
    payload = load()
    bad = deepcopy(payload)
    bad["layers"][0]["layer"]["parents"] = [{"id": "brass-reef", "min_revision": 1}]
    with pytest.raises(ValueError, match="cycle"):
        bible.resolve_bundle(bad, bad["layers"])
    bad = deepcopy(payload)
    bad["layers"][0]["layer"]["parents"] = [{"id": "first-edition", "min_revision": 1}]
    # This is also a cycle; use an unrelated root for the hierarchy case.
    bad["layers"][-1]["layer"]["parents"] = []
    with pytest.raises(ValueError, match="hierarchy"):
        bible.resolve_bundle(bad, bad["layers"])


def test_release_and_chronology_are_separate(tmp_path):
    def chronological(payload):
        payload["production"]["spoiler_policy"] = "in_universe_chronology"
    _, packets = run(tmp_path, transform=chronological)
    assert "visitor-reveal" in {e["id"] for e in packets["harbour/shadow"]["facts"]}
    assert not packets["harbour/shadow"]["later_knowledge"]


def test_missing_chronology_is_quarantined(tmp_path):
    def missing(payload):
        payload["production"]["spoiler_policy"] = "in_universe_chronology"
        payload["production"]["cutoff_work"] = "islands-tin-comet"
    _, packets = run(tmp_path, transform=missing)
    packet = packets["harbour/shadow"]
    assert "visitor-reveal" not in {e["id"] for e in packet["facts"]}
    assert any(e["reason"] == "Unknown knowledge chronology" for e in packet["uncertain"])


def test_decisions_survive_fresh_process_and_target_only_one_unit(tmp_path):
    path, _ = run(tmp_path)
    decision = {"id": "greeting-choice", "kind": "localization_decision", "revision": 1, "status": "confirmed", "source": {"ref": "invented-editor", "revision": "1"}, "scope": {"units": ["harbour/greeting"]}, "check": {"kind": "exact", "value": "The beacon is ready now."}}
    bible.decide(path, decision, "editor")
    result = subprocess.run([sys.executable, "-B", "-c", "import json,sys; from said.text import job; from said.core import bible; print(json.dumps(bible.reapply(sys.argv[1], ['harbour/greeting'], 'editor')))", str(path)], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert set(json.loads(result.stdout)["accepted"]) == {"harbour/greeting"}
    translations = json.loads((path / text.TRANSLATIONS).read_text(encoding="utf-8"))["translations"]
    assert set(translations) == {"harbour/greeting"}


def test_same_edition_label_never_leaks_between_works(tmp_path):
    def edition_fact(payload):
        layer = next(layer for layer in payload["layers"] if layer["layer"]["id"] == "first-edition")
        layer["entries"] = [{"id": "edition-event", "kind": "world_fact", "revision": 1, "status": "confirmed", "source": {"ref": "invented-cut-guide", "revision": "1"}, "scope": {}, "subject": "harbour", "predicate": "destroyed", "value": True}]
    _, own = run(tmp_path / "own", transform=edition_fact)
    assert "edition-event" in {e["id"] for e in own["harbour/greeting"]["facts"]}
    def other_edition(payload):
        edition_fact(payload)
        payload["production"]["edition"] = "first-edition"
    _, other = run(tmp_path / "other", "animated-series", other_edition)
    assert "edition-event" not in {e["id"] for e in other["harbour/greeting"]["facts"]}


def test_ancestor_memberships_are_evidence_and_missing_memberships_stay_unknown(tmp_path):
    def graph_only(payload):
        payload["production"].pop("active_continuities")
        work = next(layer["layer"] for layer in payload["layers"] if layer["layer"]["id"] == "copper-rain-map")
        work.pop("continuities")
    _, inherited = run(tmp_path / "inherited", transform=graph_only)
    assert inherited["harbour/greeting"]["query"]["continuities"] == ["reef-prime"]
    def missing(payload):
        graph_only(payload)
        work = next(layer["layer"] for layer in payload["layers"] if layer["layer"]["id"] == "copper-rain-map")
        work["parents"] = [{"id": "reef-games", "min_revision": 1}]
    _, unknown = run(tmp_path / "unknown", transform=missing)
    packet = unknown["harbour/greeting"]
    assert not packet["query"].get("continuities")
    assert "prime-loyalty" not in {e["id"] for e in packet["facts"]}
    assert "prime-loyalty" in {e["material"]["id"] for e in packet["uncertain"]}


def test_work_metadata_cannot_erase_parent_continuity():
    payload = load()
    work = next(layer["layer"] for layer in payload["layers"] if layer["layer"]["id"] == "copper-rain-map")
    work["continuities"] = ["reef-screen-reboot"]
    with pytest.raises(ValueError, match="memberships conflict"):
        bible.resolve_bundle(payload, payload["layers"])


@pytest.mark.parametrize("memberships", ["work", "ancestors"])
@pytest.mark.parametrize("reveal_rank, expected", [(10, "facts"), (30, "later_knowledge")])
def test_chronology_uses_resolved_work_continuity(tmp_path, memberships, reveal_rank, expected):
    def inherited(payload):
        payload["production"].pop("active_continuities")
        payload["production"]["spoiler_policy"] = "in_universe_chronology"
        for bundle in payload["layers"]:
            layer = bundle["layer"]
            if layer["id"] == "windows-brass-reef":
                layer["chronology_by_continuity"]["reef-prime"]["rank"] = reveal_rank
            if layer["level"] == "work" and memberships == "ancestors":
                layer.pop("continuities", None)
    _, packets = run(tmp_path, transform=inherited)
    packet = packets["harbour/shadow"]
    assert packet["query"]["continuities"] == ["reef-prime"]
    assert "visitor-reveal" in {item["id"] for item in packet[expected]}
    assert "visitor-reveal" not in {item["material"]["id"] for item in packet["uncertain"]}
