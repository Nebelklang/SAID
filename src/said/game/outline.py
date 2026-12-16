"""Bind the scenes of a game to the chapters of a story outline; SAID neither downloads nor invents the outline.
The agent supplies a JSON outline (for example from a wiki chapter list or a walkthrough contents page). Every
binding is a candidate built from separate, explainable signals, not a proven fact.

Signals per scene and chapter, each in [0, 1], combined with fixed weights:
  name        scene name tokens against chapter places, keywords and title tokens (tokens shared by several
              chapters count less: 1 / number of chapters that use the token)       weight 0.35
  quotes      an outline quote found in a line of the scene (normalised containment, or a close fuzzy match
              for short quotes); one found quote already gives 1.0                    weight 0.40
  characters  chapter characters against scene speakers by token; a character listed in many chapters
              counts less (1 / number of chapters)                                    weight 0.15
  words       IDF weighted overlap of chapter summary and keyword words with the scene text, capped   weight 0.10
A scene goes to its best chapter when the score is at least `min_score` and leads the runner-up (when there is one with a score above 0) by MARGIN.
Otherwise it is listed as ambiguous (best two too close) or unassigned (below `min_score`), with its top candidates.
"""
import difflib
import math
import re
from collections import Counter, defaultdict

from said.game import timeline
from said.game.timeline import normalise

SCHEMA = "said.game.outline.v1"
SKIPPED = timeline.SKIPPED
WEIGHTS = {"name": 0.35, "quotes": 0.40, "characters": 0.15, "words": 0.10}
MIN_SCORE = 0.20
MARGIN = 0.08
CANDIDATES = 3
FACTORS = {"place": 1.0, "keyword": 0.8, "title": 0.6}
WORDS_SATURATION = 6.0
COMMON_SCENES = 0.25       # a word in more than this share of the scenes says nothing
FUZZY_QUOTE = 0.88
FUZZY_MAX_WORDS = 12
MIN_QUOTE_CHARS = 8

MAX_CHAPTERS = 500
LIMITS = {"title": 500, "summary": 20000}
LIST_LIMITS = {"characters": (200, 200), "places": (200, 200), "keywords": (500, 200), "quotes": (200, 2000)}
_KEYS = {"title", "summary", "characters", "places", "keywords", "quotes"}
_SEPARATORS = re.compile(r"[\W_]+")


def _words(text, size):
    return {word for word in _SEPARATORS.sub(" ", text.casefold()).split() if len(word) >= size and not word.isdigit()}


def parse(outline):
    """Validate an outline document and return its chapters as clean dicts in story order."""
    if not isinstance(outline, dict) or not isinstance(outline.get("chapters"), list):
        raise ValueError("Outline must be an object with a chapters list")
    unknown = sorted(set(outline) - {"chapters"})
    if unknown:
        raise ValueError("Outline has unknown keys: %s" % ", ".join(map(str, unknown)))
    rows = outline["chapters"]
    if not rows:
        raise ValueError("Outline needs at least one chapter")
    if len(rows) > MAX_CHAPTERS:
        raise ValueError("Outline has %d chapters; at most %d are allowed" % (len(rows), MAX_CHAPTERS))
    chapters = []
    for number, row in enumerate(rows, 1):
        where = "Outline chapter %d" % number
        if not isinstance(row, dict):
            raise ValueError("%s must be an object" % where)
        unknown = sorted(set(row) - _KEYS)
        if unknown:
            raise ValueError("%s has unknown keys: %s" % (where, ", ".join(map(str, unknown))))
        title = row.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("%s needs a non-empty title string" % where)
        chapter = {"index": number - 1, "title": title.strip(), "summary": "", "characters": [], "places": [],
                   "keywords": [], "quotes": []}
        if len(chapter["title"]) > LIMITS["title"]:
            raise ValueError("%s title is longer than %d characters" % (where, LIMITS["title"]))
        if "summary" in row:
            if not isinstance(row["summary"], str):
                raise ValueError("%s summary must be a string" % where)
            if len(row["summary"]) > LIMITS["summary"]:
                raise ValueError("%s summary is longer than %d characters" % (where, LIMITS["summary"]))
            chapter["summary"] = row["summary"]
        for key, (count, size) in LIST_LIMITS.items():
            if key not in row:
                continue
            values = row[key]
            if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
                raise ValueError("%s %s must be a list of strings" % (where, key))
            if len(values) > count:
                raise ValueError("%s %s has more than %d entries" % (where, key, count))
            if any(len(item) > size for item in values):
                raise ValueError("%s %s has an entry longer than %d characters" % (where, key, size))
            chapter[key] = [item.strip() for item in values if item.strip()]
        chapters.append(chapter)
    return chapters


def _scenes(document, slot):
    """Scene name -> {lines, speakers, category, norms}."""
    texts = defaultdict(list)
    speakers = defaultdict(Counter)
    counted = Counter()
    for row in document.get("lines", []):
        scene = row.get("scene")
        counted[scene] += 1
        text = timeline._text(row, slot)
        if isinstance(text, str):
            norm = normalise(text)
            if norm:
                texts[scene].append(norm)
        if row.get("speaker"):
            speakers[scene][row["speaker"]] += 1
    table = {}
    for row in document.get("scenes", []):
        scene = row.get("scene")
        names = [item["speaker"] for item in row.get("speakers", []) if item.get("speaker")]
        table[scene] = {"lines": row.get("lines", counted.get(scene, 0)), "category": row.get("category"),
                        "speakers": names or list(speakers.get(scene, ()))}
    for scene in counted:
        table.setdefault(scene, {"lines": counted[scene], "category": None, "speakers": list(speakers.get(scene, ()))})
    for scene, entry in table.items():
        entry["norms"] = texts.get(scene, [])
    return table


class _Index:
    def __init__(self, chapters):
        count = len(chapters)
        self.count = count
        name = defaultdict(dict)       # token -> {chapter: factor}
        people = defaultdict(dict)     # token -> {chapter: {character display name}}
        words = defaultdict(set)       # token -> chapters
        self.quotes = []               # (chapter, normalised quote, tokens)
        for chapter in chapters:
            at = chapter["index"]
            for kind, source, size in (("title", [chapter["title"]], 3), ("keyword", chapter["keywords"], 3),
                                       ("place", chapter["places"], 2)):
                for text in source:
                    for token in _words(text, size):
                        if FACTORS[kind] > name[token].get(at, 0):
                            name[token][at] = FACTORS[kind]
            for person in chapter["characters"]:
                for token in _words(person, 3):
                    people[token].setdefault(at, set()).add(person)
            for token in _words(chapter["summary"], 4) | set().union(*[_words(item, 4) for item in chapter["keywords"]] or [set()]):
                words[token].add(at)
            for quote in chapter["quotes"]:
                norm = normalise(quote)
                tokens = [token for token in norm.split() if len(token) >= 3]
                if tokens and len(norm) >= MIN_QUOTE_CHARS and len(norm.split()) >= 2:
                    self.quotes.append((at, norm, tokens))
        self.name = {token: (owners, len(owners)) for token, owners in name.items()}
        self.people = {token: (owners, len(owners)) for token, owners in people.items()}
        self.words = {token: (owners, math.log((count + 1) / len(owners))) for token, owners in words.items()}


def _name_tokens(scene):
    return _words(str(scene), 2)


def _quote_hits(index, scenes):
    postings = defaultdict(set)
    for scene, entry in scenes.items():
        for norm in entry["norms"]:
            for token in norm.split():
                if len(token) >= 3:
                    postings[token].add(scene)
    common = max(20, int(len(scenes) * 0.1))
    counts = defaultdict(Counter)      # scene -> {chapter: number of quotes found}
    for chapter, quote, tokens in index.quotes:
        rare = [token for token in set(tokens) if 0 < len(postings.get(token, ())) <= common] or \
               [token for token in set(tokens) if token in postings]
        if not rare:
            continue
        seen = Counter()
        for token in rare:
            seen.update(postings[token])
        need = math.ceil(0.6 * len(rare))
        padded = " %s " % quote
        size = len(quote.split())
        for scene, count in seen.items():
            if count < need:
                continue
            found = False
            for norm in scenes[scene]["norms"]:
                if padded in " %s " % norm:
                    found = True
                    break
                if size <= FUZZY_MAX_WORDS and 0.6 * size <= len(norm.split()) <= 1.6 * size:
                    matcher = difflib.SequenceMatcher(None, quote, norm, autojunk=False)
                    if matcher.real_quick_ratio() >= FUZZY_QUOTE and matcher.quick_ratio() >= FUZZY_QUOTE \
                            and matcher.ratio() >= FUZZY_QUOTE:
                        found = True
                        break
            if found:
                counts[scene][chapter] += 1
    return counts


def _signals(index, scene, entry, common_words, quote_counts):
    """Per chapter: {signal: (score, evidence)} for chapters with any signal."""
    found = defaultdict(dict)
    tokens = _name_tokens(scene)
    gained, matched = defaultdict(float), defaultdict(list)
    for token in sorted(tokens & index.name.keys()):
        owners, df = index.name[token]
        for chapter, factor in owners.items():
            gained[chapter] += factor / df
            matched[chapter].append(token)
    for chapter, value in gained.items():
        found[chapter]["name"] = (min(1.0, value), matched[chapter])
    speaker_tokens = set()
    for speaker in entry["speakers"]:
        speaker_tokens |= _words(str(speaker), 3)
    best = {}
    for token in speaker_tokens & index.people.keys():
        owners, df = index.people[token]
        for chapter, names in owners.items():
            for person in names:
                best[(chapter, person)] = max(best.get((chapter, person), 0.0), 1.0 / df)
    gained, matched = defaultdict(float), defaultdict(list)
    for (chapter, person), weight in best.items():
        gained[chapter] += weight
        matched[chapter].append(person)
    for chapter, value in gained.items():
        found[chapter]["characters"] = (min(1.0, value), sorted(matched[chapter]))
    scene_words = set()
    for norm in entry["norms"]:
        scene_words.update(token for token in norm.split() if len(token) >= 4)
    scene_words -= common_words
    scene_words -= tokens
    gained, matched = defaultdict(float), defaultdict(list)
    for token in scene_words & index.words.keys():
        owners, idf = index.words[token]
        for chapter in owners:
            gained[chapter] += idf
            matched[chapter].append((idf, token))
    for chapter, value in gained.items():
        top = [token for _, token in sorted(matched[chapter], key=lambda item: (-item[0], item[1]))[:5]]
        found[chapter]["words"] = (min(1.0, value / WORDS_SATURATION), top)
    for chapter, count in quote_counts.get(scene, {}).items():
        found[chapter]["quotes"] = (1.0, count)
    return found


def _combine(signals):
    return sum(WEIGHTS[key] * value[0] for key, value in signals.items())


def _evidence(signals):
    return {"name": signals.get("name", (0, []))[1], "quotes": signals.get("quotes", (0, 0))[1],
            "characters": signals.get("characters", (0, []))[1], "words": signals.get("words", (0, []))[1]}


def match(lines_document, outline, *, language=None, min_score=MIN_SCORE):
    chapters = parse(outline)
    if isinstance(min_score, bool) or not isinstance(min_score, (int, float)) or not 0 <= min_score <= 1:
        raise ValueError("min_score must be a number between 0 and 1")
    slot = timeline._slot(lines_document, language)
    table = _scenes(lines_document, slot.get("slot"))
    kept = {name: entry for name, entry in table.items() if entry["category"] not in SKIPPED}
    skipped = len(table) - len(kept)
    fallback = not kept and bool(table)
    if fallback:
        kept, skipped = table, 0
    index = _Index(chapters)
    scene_count = len(kept)
    appearing = Counter()
    for entry in kept.values():
        appearing.update({token for norm in entry["norms"] for token in norm.split() if len(token) >= 4})
    common_words = {token for token, count in appearing.items() if scene_count >= 4 and count > COMMON_SCENES * scene_count}
    quote_counts = _quote_hits(index, kept)
    assigned = defaultdict(list)
    ambiguous, unassigned = [], []
    for name in sorted(kept, key=str):
        entry = kept[name]
        signals = _signals(index, name, entry, common_words, quote_counts)
        ranked = sorted(((round(_combine(value), 4), chapter) for chapter, value in signals.items()),
                        key=lambda item: (-item[0], item[1]))
        top = [{"chapter": chapter, "title": chapters[chapter]["title"], "score": score,
                "evidence": _evidence(signals[chapter])} for score, chapter in ranked[:CANDIDATES]]
        row = {"scene": name, "lines": entry["lines"]}
        best = ranked[0][0] if ranked else 0.0
        second = ranked[1][0] if len(ranked) > 1 else 0.0
        if not ranked or best < min_score:
            unassigned.append({**row, "reason": "below_min_score", "candidates": top})
        elif second > 0 and best - second < MARGIN:
            ambiguous.append({**row, "reason": "ambiguous", "candidates": top})
        else:
            assigned[ranked[0][1]].append({**row, "score": best, "evidence": _evidence(signals[ranked[0][1]])})
    result_chapters, order = [], []
    for chapter in chapters:
        rows = sorted(assigned.get(chapter["index"], []), key=lambda row: (-row["score"], str(row["scene"])))
        order.extend(row["scene"] for row in rows)
        result_chapters.append({"index": chapter["index"], "title": chapter["title"], "scenes": rows,
                                "lines": sum(row["lines"] for row in rows)})
    placed = sum(len(row["scenes"]) for row in result_chapters)
    return {"schema": SCHEMA, "status": "candidate", "language": slot.get("language"),
            "min_score": min_score, "margin": MARGIN, "weights": dict(WEIGHTS),
            "chapters": result_chapters, "ambiguous": ambiguous, "unassigned": unassigned, "order": order,
            "totals": {"chapters": len(chapters), "chapters_with_scenes": sum(1 for row in result_chapters if row["scenes"]),
                       "scenes": scene_count, "assigned": placed, "ambiguous": len(ambiguous),
                       "unassigned": len(unassigned), "skipped_interface": skipped},
            "used_skipped_scenes": fallback}


def summarise(result):
    """Drop evidence and candidates: scene names only."""
    short = dict(result)
    short["chapters"] = [{**row, "scenes": [scene["scene"] for scene in row["scenes"]]} for row in result["chapters"]]
    short["ambiguous"] = [row["scene"] for row in result["ambiguous"]]
    short["unassigned"] = [row["scene"] for row in result["unassigned"]]
    return short
