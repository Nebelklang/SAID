"""RAGE caption payload rules for the standalone subtitle overlay."""

from said.core.provenance import hash_bytes
from said.text.subtitle_conform import Grammar

TIMING_TOKEN = r"~sl:[^~\r\n]*~"

# Treat the complete tilde-delimited token as opaque even for unlisted codes.
GRAMMAR = Grammar(
    encoding="utf-8",
    breaks=r"(?i:~n~)",
    timing=TIMING_TOKEN,
    rage_control=r"~[^~\r\n]*~",
    extra_unknown=r"~",
)


def capture(reader, asset, locator, display_ms=None):
    """Make a private cache source from the existing reader and a verified cue address."""
    namespace, key = locator
    text = reader.raw((namespace, key))
    if text is None:
        raise ValueError("Missing RAGE caption row")
    return {"address": [asset, namespace, key], "encoding": GRAMMAR.encoding, "text": text,
            "sha256": hash_bytes(text.encode(GRAMMAR.encoding)), "display_ms": display_ms}
