"""Legacy syllable diagnostic; never an acceptance gate."""
import re
_VOWELS = 'aeiouyäöü'
_DIPHTHONGS = ('ie', 'ei', 'ai', 'au', 'eu', 'äu', 'oi', 'ui', 'ey', 'ay', 'ue')
_WORD = re.compile('[A-Za-zÄÖÜäöüß]+(?:-[A-Za-zÄÖÜäöüß]+)*')

def words(text: str) -> list[str]:
    """Words as the speaker says them: hyphenated compounds split into their parts."""
    out: list[str] = []
    for match in _WORD.finditer(text or ''):
        out.extend((part for part in match.group(0).split('-') if part))
    return out

def syllables_in_word(word: str) -> int:
    w = word.casefold()
    if not w:
        return 0
    count = 0
    index = 0
    length = len(w)
    while index < length:
        c = w[index]
        if c in _VOWELS:
            if c == 'u' and index > 0 and (w[index - 1] == 'q') and (index + 1 < length) and (w[index + 1] in _VOWELS):
                index += 1
                continue
            count += 1
            pair = w[index:index + 2]
            if pair in _DIPHTHONGS and pair != 'ue':
                index += 2
                continue
            index += 1
            while index < length and w[index] in _VOWELS and (w[index] == w[index - 1]):
                index += 1
            continue
        index += 1
    return max(count, 1)

def syllables(text: str) -> int:
    return sum((syllables_in_word(word) for word in words(text)))
