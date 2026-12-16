"""Guess which language a pile of game text is written in, and which audio branch speaks which language.

Both answers are candidates derived from the files alone: function words for the text, and the branch
name's last token for the audio. A branch only gets a language that the game's own text also contains.
"""
import json
import re
from collections import Counter
from importlib.resources import files

def _load():
    """Function words and name tokens live in per-language data files, next to the code that reads them."""
    words, names = {}, {}
    for folder in sorted(files(__package__).joinpath("locales").iterdir(), key=lambda item: item.name):
        data = json.loads(folder.joinpath("language.json").read_text(encoding="utf-8"))
        names[folder.name] = data["names"]
        if data["words"]:
            words[folder.name] = data["words"]
    return words, names


WORDS, NAMES = _load()
SCRIPTS = (("ja", re.compile("[\u3040-\u30ff]")), ("ko", re.compile("[\uac00-\ud7af]")),
           ("ru", re.compile("[\u0400-\u04ff]")), ("zh", re.compile("[\u4e00-\u9fff]")))
TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)
MIN_HITS = 20


def detect(texts):
    """Language code for the texts, or None when the evidence is thin or two languages are close."""
    joined = " ".join(texts).lower()
    letters = sum(1 for char in joined if char.isalpha())
    for code, pattern in SCRIPTS:
        if letters and len(pattern.findall(joined)) * 5 >= letters:
            return code
    words = Counter(TOKEN.findall(joined))
    hits = sorted(((sum(words[word] for word in vocabulary), code) for code, vocabulary in WORDS.items()), reverse=True)
    best, second = hits[0], hits[1]
    return best[1] if best[0] >= MIN_HITS and best[0] * 2 >= second[0] * 3 else None


def assign(branches, languages):
    """Map branch names to language codes: by the name's last token, then one leftover branch by elimination."""
    languages = [code for code in dict.fromkeys(languages) if code]
    out = {}
    for branch in sorted(set(branches)):
        tokens = [token for token in re.split(r"[^a-z]+", branch.lower()) if token]
        if not tokens:
            continue
        fits = [code for code in languages if tokens[-1] in NAMES.get(code, ())]
        if len(fits) == 1 and (len(tokens) > 1 or len(tokens[-1]) > 1):
            out[branch] = fits[0]
    if len(set(out.values())) != len(out):
        return {}
    rest_branches = sorted(set(branches) - set(out))
    rest_languages = [code for code in languages if code not in out.values()]
    # One branch left over: it speaks the only language left, or the game's first (primary) text language.
    if out and len(rest_branches) == 1 and rest_languages and (len(rest_languages) == 1 or rest_languages[0] == languages[0]):
        out[rest_branches[0]] = rest_languages[0]
    return out
