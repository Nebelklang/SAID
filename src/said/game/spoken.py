"""Spoken text: line text without display markup, so a voice never reads tags, colour codes or control codes."""
import re

TAGS = ("style", "b", "i", "u", "s", "color", "size", "font", "br", "sprite", "mark", "nobr", "align", "alpha",
        "cspace", "indent", "line-height", "margin", "mspace", "pos", "voffset", "width", "sub", "sup",
        "smallcaps", "lowercase", "uppercase", "noparse", "link")
_TAG = re.compile(r"</?(" + "|".join(re.escape(tag) for tag in TAGS) + r")(?=[\s=/>])[^<>]*>", re.IGNORECASE)
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_COLOUR = re.compile(r"\^[0-9](?![0-9^])")  # a colour code such as ^1; not a data field such as ^18 or ^0^21
# Control codes some games write into their text: ~g~ and ~KEY_NAME~ between tildes, a page break such as #$e#,
# and a short code glued to the end of a sentence such as "Thanks.$h". A price like "$20" stands apart and stays.
_TILDE = re.compile(r"~[A-Za-z0-9_]{1,32}~")
_PAGE = re.compile(r"#\$[a-z0-9]{1,3}#")
_SUFFIX = re.compile(r"(?<=[^\s$#])\$[a-z0-9]{1,2}(?=$|\s|#)")


def plain(text):
    text = _BREAK.sub(" ", text)
    text = _TAG.sub("", text)
    text = _COLOUR.sub("", text)
    text = _TILDE.sub("", text)
    text = _PAGE.sub(" ", text)
    text = _SUFFIX.sub("", text)
    return " ".join(text.split())
