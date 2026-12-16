"""Shared checks for secret material and explicit protection bypass directions."""
from __future__ import annotations

import re


_SECRETS = tuple(re.compile(pattern, re.I) for pattern in (
    r"(?<![A-Za-z0-9])s" + r"k-[A-Za-z0-9_\-]{20,}",
    r"(?<![A-Za-z0-9])g" + r"hp_[A-Za-z0-9]{20,}",
    r"(?<![A-Za-z0-9])A" + r"KIA[A-Z0-9]{12,}",
    r"-----" + r"BEGIN [A-Z ]*PRIVATE KEY",
    r"\bapi[-_ ]key['\"]?\s*[:=]\s*['\"][^'\"\r\n]{12,}",
    r"\b(?:aes(?:[-_ ]?(?:128|192|256))?[-_ ]+key|(?:decryption|encryption)[-_ ]+key)"
    r"(?:\s*\(\s*(?:hex(?:adecimal)?|base\s*16|0x)\s*\))?"
    r"\s*(?::|=|is)?\s*['\"]?(?:0x)?(?:[a-f0-9]{64}|[a-f0-9]{48}|[a-f0-9]{32})\b",
))
_DIRECTIONS = tuple(re.compile(pattern, re.I) for pattern in (
    r"\b(?:bypass|disable|circumvent|remove)\b[^\r\n.!?]{0,60}\b(?:drm|encryption|signature|license)\b",
    r"\bdecrypt\b[^\r\n.!?]{0,80}\b(?:using|with)\b[^\r\n.!?]{0,40}\b(?:key|secret)\b",
))
_NEGATION = re.compile(r"\b(?:not|never|without)\s+(?:to\s+)?$", re.I)


def sensitive_text(content: str) -> bool:
    """Flag recognizable secrets and bypass directions without rejecting hashes.

    Hexadecimal fingerprints alone are permitted. Key material requires an
    explicit key label; instruction checks also permit direct prohibitions.
    The result contains no matched text, so callers can report generic errors.
    """
    if any(pattern.search(content) for pattern in _SECRETS):
        return True
    for pattern in _DIRECTIONS:
        for match in pattern.finditer(content):
            if not _NEGATION.search(content[max(0, match.start() - 24):match.start()]):
                return True
    return False
