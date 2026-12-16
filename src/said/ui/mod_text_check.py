"""Local review hints for a pair of existing mod strings. No acceptance decision."""

from said.text import protection


def inspect_line(source: str, target: str) -> list[str]:
    """Return stable UI codes only. An empty list says nothing about meaning or fluency."""
    if not target.strip():
        return ["missing_translation"] if source.strip() else []

    hints = []
    if source.strip() == target.strip():
        visible, _ = protection.mask(source)
        if any(char.isalpha() for char in visible):
            hints.append("unchanged_text")

    # A sentinel index is a placeholder fault, not a change to an in-game number.
    visible_target, unresolved = protection._SENTINEL_RE.subn(" ", target)
    parity = protection.compare(source, visible_target)
    if (unresolved or parity["hard_missing"] or parity["hard_extra"] or
            any(error.startswith("printf:") for error in parity["errors"])):
        hints.append("placeholder_mismatch")
    if any(warning.startswith("Numbers differ.") for warning in parity["warnings"]):
        hints.append("numbers_changed")
    if any(parity["soft"][kind]["source"] != parity["soft"][kind]["target"]
           for kind in ("style", "modifier")):
        hints.append("markup_changed")
    if protection.line_breaks(source) != protection.line_breaks(target):
        hints.append("line_breaks_changed")
    if target.count("\ufffd") > source.count("\ufffd"):
        hints.append("replacement_character")
    return hints
