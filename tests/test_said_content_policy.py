"""Synthetic content checks shared by profile validation and release scanning."""
import pytest

from said.core.content_policy import sensitive_text


@pytest.mark.parametrize("content", [
    "s" + "k-" + "x" * 24,
    "g" + "hp_" + "x" * 24,
    "a" + "kia" + "x" * 16,
    "api_" + "key='" + "x" * 24 + "'",
    '"api_' + 'key": "' + "x" * 24 + '"',
])
def test_credentials_are_sensitive(content):
    assert sensitive_text(content)


@pytest.mark.parametrize("kind", ["", "RSA ", "EC ", "OPENSSH ", "ENCRYPTED "])
def test_private_key_headers_are_sensitive(kind):
    assert sensitive_text("-----BEGIN " + kind + "PRIVATE KEY-----")


@pytest.mark.parametrize("length", [32, 48, 64])
@pytest.mark.parametrize("label", ["AES key 0x", "AES-256 key = ", "decryption key: ", "encryption key is "])
def test_labelled_hex_keys_are_sensitive(length, label):
    assert sensitive_text(label + "a" * length)


@pytest.mark.parametrize("content", [
    "By" + "pass DRM checks before loading assets",
    "Dis" + "able signature verification",
    "De" + "crypt the archive using the extracted key",
])
def test_explicit_bypass_directions_are_sensitive(content):
    assert sensitive_text(content)


@pytest.mark.parametrize("content", [
    "a" * 64,
    "SHA256: " + "0123456789abcdef" * 4,
    "Evidence fingerprint " + "a" * 32,
    "document_only_no_bypass",
    "Encrypted archives are unsupported; document encryption without bypass.",
    "Never by" + "pass DRM checks.",
    "Do not de" + "crypt the archive with a key.",
    "Use the API key from the environment, without embedding its value.",
])
def test_fingerprints_and_policy_descriptions_are_permitted(content):
    assert not sensitive_text(content)
