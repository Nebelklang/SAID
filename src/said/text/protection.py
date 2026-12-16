"""Format-specific hard token parity, editable soft markup, and masking.

Arguments and objects require exact multiset parity. Layout, style, and
argument modifiers may change with warnings; style must remain balanced.
"""
from __future__ import annotations
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any
SENTINEL = '\u27e6{}\u27e7'
_SENTINEL_RE = re.compile(r'⟦(\d+)⟧')
_BRACE = '\\{[A-Za-z0-9_]{1,40}(?:\\|[A-Za-z0-9_]+(?:\\([^(){}]*\\))?)?\\}'
_COMPOSITE = '\\{[A-Za-z0-9_]{1,40}(?:,-?\\d+)?(?::[^{}]+)?\\}'
_MODIFIER = '\\{[A-Za-z0-9_]{1,40}\\}\\|(?:plural|gender|hpp|ordinal)\\([^()]*\\)'
_ANGLE = '</?[A-Za-z][A-Za-z0-9_.\\-]*(?:\\([^()<>\\n]*\\))?(?:[ =][^<>\\n]*)?/?>|</>'
_PRINTF = '%(?:\\d+\\$)?[-+0#]*\\d*(?:\\.\\d+)?[sdifuxXcegEG]|%%'
_ESCAPED_NEWLINE = '\\\\[nrt]'
PROFILES: dict[str, dict[str, str]] = {'unreal': {'modifier': _MODIFIER, 'argument': _BRACE, 'tag': _ANGLE, 'escape': _ESCAPED_NEWLINE}, 'unity': {'argument': _COMPOSITE, 'tag': _ANGLE, 'escape': _ESCAPED_NEWLINE}, 'printf': {'argument': _PRINTF, 'escape': _ESCAPED_NEWLINE}, 'generic': {'modifier': _MODIFIER, 'argument': f'(?:{_COMPOSITE})|(?:{_BRACE})|(?:{_PRINTF})', 'tag': _ANGLE, 'escape': _ESCAPED_NEWLINE}}
_TAG_CLASSES = {'layout': '<(?:br\\s*/?|pb(?:\\([^<>]*\\))?|nbsp)>', 'style': '</>|</?(?:color|size|font)(?:\\([^<>]*\\)|[ =][^<>]*)?>|</?[biu]>|<i\\((?:on|off)\\)>'}
TOKEN_CLASSES: dict[str, dict[str, str]] = {name: {'argument': 'argument', 'modifier': 'modifier', 'escape': 'layout', 'tag': 'object', **_TAG_CLASSES} for name in PROFILES}

def _classify(kind: str, text: str, profile: str) -> str:
    rules = TOKEN_CLASSES[profile]
    if kind == 'tag':
        for token_class in ('layout', 'style'):
            if re.fullmatch(rules[token_class], text, re.I):
                return token_class
    return rules[kind]
FORMAT_PROFILE = {'locres': 'unreal', 'unreal-locres-jsonl': 'unreal', 'unity-localization-csv': 'unity'}

@dataclass(frozen=True)
class Token:
    kind: str
    text: str
    start: int
    end: int
    token_class: str = 'object'

def _pattern(profile: str) -> re.Pattern[str]:
    if profile not in PROFILES:
        raise ValueError(f'unknown text profile {profile!r}; known: {sorted(PROFILES)}')
    parts = [f'(?P<{kind}>{regex})' for kind, regex in PROFILES[profile].items()]
    return re.compile('|'.join(parts))

def tokens(text: str, profile: str='generic') -> list[Token]:
    found = []
    pattern = re.compile(_pattern(profile).pattern + '|(?P<newline>\\r\\n|[\\r\\n])')
    for match in pattern.finditer(text):
        kind = next((name for name, value in match.groupdict().items() if value is not None))
        if kind == 'newline':
            kind = 'escape'
        found.append(Token(kind, match.group(0), match.start(), match.end(), _classify(kind, match.group(0), profile)))
    return found

def line_breaks(text: str) -> int:
    return text.count('\n') + len(re.findall('\\\\n', text)) + len(re.findall('<br\\s*/?>', text, flags=re.I))

def mask(text: str, profile: str='generic', hard_only: bool=False) -> tuple[str, list[str]]:
    found = [t for t in tokens(text, profile) if not hard_only or t.token_class in ('argument', 'object')]
    pieces, kept, last = ([], [], 0)
    for index, token in enumerate(found):
        pieces.append(text[last:token.start])
        pieces.append(SENTINEL.format(index))
        kept.append(token.text)
        last = token.end
    pieces.append(text[last:])
    return (''.join(pieces), kept)

def unmask(masked: str, kept: list[str]) -> str:
    used: Counter[int] = Counter()

    def put(match: re.Match[str]) -> str:
        index = int(match.group(1))
        if index >= len(kept):
            raise ValueError(f'sentinel {match.group(0)} has no token (only {len(kept)})')
        used[index] += 1
        if used[index] > 1:
            raise ValueError(f'sentinel {match.group(0)} appears twice')
        return kept[index]
    return _SENTINEL_RE.sub(put, masked)

def _style_balance(found: list[Token]) -> Counter[str]:
    opened: list[str] = []
    unmatched: Counter[str] = Counter()
    for token in found:
        if token.token_class != 'style':
            continue
        text = token.text.lower()
        name = re.match('</?([a-z]+)', text)
        family = name.group(1) if name else ''
        bare_close = text in ('<color>', '<size>', '<font>') and family in opened
        closing = text.startswith('</') or text == '<i(off)>' or bare_close
        if closing:
            if text == '</>' and opened:
                opened.pop()
            elif family in opened:
                index = len(opened) - 1 - opened[::-1].index(family)
                opened.pop(index)
            else:
                unmatched[family or 'anonymous'] += 1
        else:
            opened.append(family)
    unmatched.update(opened)
    return unmatched

def _numeric_marks(text, protected):
    """Compare visible digit groups only. Locale conversions need review, not rejection."""
    from unicodedata import decimal

    cursor = 0
    values = []
    for token in protected:
        values.append(text[cursor:token.start])
        cursor = token.end
    values.append(text[cursor:])
    plain = " ".join(values).translate(str.maketrans("\u2212\uff0d\uff05", "--%"))
    return [(bool(sign), "".join(str(decimal(d)) for d in digits), unit)
            for sign, digits, unit in re.findall(r"(-[ \t]?)?(\d+)(?:[ \t\u00a0\u202f]*(%|\u2030))?", plain)]


def compare(source: str, target: str, profile: str='generic') -> dict[str, Any]:
    source_tokens, target_tokens = (tokens(source, profile), tokens(target, profile))
    src = Counter((t.text for t in source_tokens if t.token_class in ('argument', 'object')))
    dst = Counter((t.text for t in target_tokens if t.token_class in ('argument', 'object')))
    modifier_names = {name for t in source_tokens + target_tokens if t.token_class == 'modifier' for name in re.findall('\\{([A-Za-z0-9_]+)\\}', t.text)}
    for name in modifier_names:
        token = '{' + name + '}'
        for counts, found in ((src, source_tokens), (dst, target_tokens)):
            counts[token] = int(any((token == t.text or (t.token_class == 'modifier' and token in t.text) for t in found)))
    missing, extra = (sorted((src - dst).elements()), sorted((dst - src).elements()))
    errors = [f'Missing: {text}' for text in missing] + [f'Extra: {text}' for text in extra]
    source_balance = _style_balance(source_tokens)
    target_balance = _style_balance(target_tokens)
    if any((not source_balance[family] for family in target_balance)):
        errors.append('Unbalanced target style')
    leftover = _SENTINEL_RE.findall(target)
    if leftover:
        errors.append(f'Unresolved placeholder sentinels: {len(leftover)}')
    warnings = []
    if (re.search(r"\d", source) or re.search(r"\d", target)) and (
            _numeric_marks(source, source_tokens) != _numeric_marks(target, target_tokens)):
        warnings.append("Numbers differ. Check the values and formatting.")
    soft = {}
    for token_class in ('layout', 'style', 'modifier'):
        original = Counter((t.text for t in source_tokens if t.token_class == token_class))
        translated = Counter((t.text for t in target_tokens if t.token_class == token_class))
        soft[token_class] = {'source': dict(original), 'target': dict(translated)}
        if original != translated:
            warnings.append(f'{token_class}: source={dict(original)}, target={dict(translated)}')
    order_src = [t.text for t in source_tokens if t.kind == 'argument']
    order_dst = [t.text for t in target_tokens if t.kind == 'argument']
    printf_dst = [t for t in order_dst if t.startswith('%') and t != '%%']
    numbered = [bool(re.match('%\\d+\\$', t)) for t in printf_dst]
    if any(numbered) and (not all(numbered)):
        errors.append('printf: mixed numbered and sequential conversions')
    sequential = lambda order: [t for t in order if t.startswith('%') and t != '%%' and (not re.match('%\\d+\\$', t))]
    if sequential(order_src) != sequential(order_dst):
        errors.append('printf: sequential conversion order or type changed')
    if not missing and (not extra) and (order_src != order_dst):
        warnings.append('Argument order changed; review meaning')
    if source and (not target.strip()):
        errors.append('Empty translation')
    return {'ok': not errors, 'errors': errors, 'warnings': warnings, 'hard_missing': missing, 'hard_extra': extra, 'soft': soft, 'source_tokens': len(source_tokens), 'target_tokens': len(target_tokens)}

def parity_survey(pairs, profile: str='generic') -> dict[str, Any]:
    counts = dict(ok=0, errors=0, warnings=0, hard_errors=0, empty=0)
    errors: Counter[str] = Counter()
    for source, target in pairs:
        result = compare(source, target, profile)
        counts['ok' if result['ok'] else 'errors'] += 1
        counts['warnings'] += bool(result['warnings'])
        counts['empty'] += 'Empty translation' in result['errors']
        counts['hard_errors'] += any((e != 'Empty translation' for e in result['errors']))
        errors.update(result['errors'])
    return {**counts, 'error_counts': dict(errors.most_common())}
