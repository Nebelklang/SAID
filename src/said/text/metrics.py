"""Optional locale diagnostics; unavailable estimates never become acceptance gates."""
from __future__ import annotations


def syllable_count(text: str, locale: str) -> int | None:
    if locale.split("-")[0].lower() == "de":
        from .locales.de.metrics import syllables
        return syllables(text)
    return None


def syllable_ratio(source: str, target: str, source_locale: str, target_locale: str) -> float | None:
    source_count = syllable_count(source, source_locale)
    target_count = syllable_count(target, target_locale)
    if not source_count or target_count is None:
        return None
    return target_count / source_count
