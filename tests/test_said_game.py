"""Structural templates are safe declarations, not installed-build evidence."""
import copy

import pytest

from said.game import profiles


@pytest.mark.parametrize("name", ["synthetic-demo", "unreal-locres-template"])
def test_shipped_profiles_validate(name):
    result = profiles.validate(profiles.load(name))
    assert result["ok"], result
    assert result["deployment_supported"] is False


@pytest.mark.parametrize("change", [
    lambda p: p.update(unrecognized=True),
    lambda p: p["title"].update(text_payload="copied content"),
    lambda p: p["build_identity"].update(required_relative_paths=["../escape"]),
    lambda p: p["build_identity"].update(required_relative_paths=["/absolute"]),
    lambda p: p["build_identity"].update(structure_hashes=[{"kind": "tree", "value": None, "note": "unknown"}]),
    lambda p: p["engine"]["sdk_adapters"].update(text="unshipped.adapter"),
    lambda p: p.update(public_release_allowed=False),
    lambda p: p.update(release_status="unreleased_private"),
])
def test_mutations_block_profile(change):
    profile = profiles.load("synthetic-demo")
    change(profile)
    assert not profiles.validate(profile)["ok"]


@pytest.mark.parametrize("category", ["audio_voice", "video_with_audio", "lip_face_data", "subtitles"])
def test_unshipped_processing_cannot_be_claimed(category):
    profile = profiles.load("synthetic-demo")
    profile["assets"][category]["supported"] = True
    assert not profiles.validate(profile)["ok"]


def test_measured_roundtrip_status_needs_evidence():
    profile = profiles.load("synthetic-demo")
    profile["roundtrip_status"]["text"]["R0_byte_identical"]["status"] = "verified"
    assert not profiles.validate(profile)["ok"]


def test_template_cannot_claim_verified_evidence():
    profile = profiles.load("unreal-locres-template")
    profile["assets"]["text"]["evidence"]["confidence"] = "verified_public_install"
    assert not profiles.validate(profile)["ok"]


@pytest.mark.parametrize("value", [None, [], "invalid", {}, {"build_identity": None}, {"assets": []}, {"engine": {"sdk_adapters": None}}])
def test_malformed_profiles_return_errors(value):
    assert not profiles.validate(value)["ok"]


@pytest.mark.parametrize("content", [
    "AES " + "key 0x" + "0123456789abcdef" * 2,
    "-----BEGIN " + "PRIVATE KEY----- ...",
    "-----BEGIN RSA " + "PRIVATE KEY----- ...",
    "s" + "k-" + "x" * 24,
    "g" + "hp_" + "x" * 24,
    "A" + "KIA" + "X" * 16,
    "api_" + "key='" + "x" * 24 + "'",
    "By" + "pass DRM checks before loading assets",
    "De" + "crypt the archive using the extracted key",
])
@pytest.mark.parametrize("location", ["summary", "mitigation", "title", "evidence", "list"])
def test_sensitive_content_in_allowed_strings_is_rejected(content, location):
    profile = profiles.load("synthetic-demo")
    if location in {"summary", "mitigation"}:
        profile["known_pitfalls"] = [{"id": "example", "severity": "low", "summary": "Check", "mitigation": "Review", "evidence": "Synthetic"}]
        profile["known_pitfalls"][0][location] = content
    elif location == "title":
        profile["title"]["display_name"] = content
    elif location == "evidence":
        profile["assets"]["text"]["evidence"]["source"] = content
    else:
        profile["build_identity"]["negative_guards"] = [content]
    result = profiles.validate(profile)
    assert not result["ok"]
    assert "profile: sensitive content is forbidden" in result["errors"]
    assert content not in str(result)


def test_fingerprints_and_document_only_encryption_notes_remain_valid():
    profile = profiles.load("synthetic-demo")
    profile["known_pitfalls"] = [{
        "id": "example", "severity": "low", "summary": "SHA256 " + "a" * 64,
        "mitigation": "Encrypted archives are unsupported; document encryption without bypass.", "evidence": "Synthetic"}]
    assert profiles.validate(profile)["ok"]


def test_key_with_format_hint_is_rejected_inside_structure_hash_note():
    profile = profiles.load("synthetic-demo")
    note = profile["build_identity"]["structure_hashes"][0]
    note["note"] = "Example AES key (hex): " + "0123456789abcdef" * 2
    result = profiles.validate(profile)
    assert result["errors"] == ["profile: sensitive content is forbidden"]
    assert not result["ok"]
    note["note"] = "Structure fingerprint (hex): " + "0123456789abcdef" * 4
    assert profiles.validate(profile)["ok"]
