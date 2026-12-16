"""Translation sheet: hands out the lines that have no target-language text in a checkable form and takes the result back.
SAID does not translate; a person or a tool outside SAID fills the sheet, and SAID only checks and applies it.
"""
import copy
from collections import Counter
import re

from said.game import spoken

SHEET = "said.game.translation-sheet.v1"
CHECK = "said.game.translation-check.v1"
PLACEHOLDER = re.compile(r"%(?:\d+\$)?[-+#0]*\d*(?:\.\d+)?[sdifuxXcoeEgG]|\{[A-Za-z_0-9]*\}")


def _wanted(plan_document):
    return {item["line"]: item for item in plan_document["items"] if item["action"] == "produce" and item["needs_translation"]
            and not item.get("needs_transcription")}


def sheet(plan_document, *, chapter=None, context=2):
    if type(context) is not int or not 0 <= context <= 5:
        raise ValueError("Context must be between 0 and 5")
    items = plan_document["items"]
    if chapter is not None and not any(item["scene"] == chapter for item in items):
        raise ValueError("Unknown chapter")
    entries, waiting = [], 0
    for item in items:
        if chapter is not None and item["scene"] != chapter:
            continue
        if item.get("needs_transcription"):
            waiting += 1
            continue
        if item["action"] != "produce" or not item["needs_translation"]:
            continue
        scene = [row for row in items if row["scene"] == item["scene"]]
        position = next(number for number, row in enumerate(scene) if row["line"] == item["line"])

        def near(rows):
            return [{"speaker": row["speaker"], "text": row["speech_source"]} for row in rows]
        entries.append({"line": item["line"], "scene": item["scene"], "speaker": item["speaker"],
                        "source": item["speech_source"], "source_raw": item["text_source"],
                        "before": near(scene[max(0, position - context):position]) if context else [],
                        "after": near(scene[position + 1:position + 1 + context]) if context else [],
                        "target": ""})
    return {"schema": SHEET, "target": plan_document["target"], "source_language": plan_document["source_language"],
            "chapter": chapter, "entries": entries,
            "totals": {"entries": len(entries), "characters": sum(len(entry["source"]) for entry in entries),
                       "needs_transcription": waiting}}


def _ending(text):
    return "question" if text.endswith("?") else "exclamation" if text.endswith("!") else "other"


def _evaluate(plan_document, sheet_document, require_all):
    problems, warnings, accepted, pending = [], [], {}, 0

    def result(ok_entries):
        return {"schema": CHECK, "ok": not problems, "accepted": len(ok_entries), "pending": pending,
                "problems": problems, "warnings": warnings}
    if not isinstance(sheet_document, dict) or sheet_document.get("schema") != SHEET:
        problems.append({"line": None, "problem": "Wrong sheet schema"})
        return result({}), {}
    if sheet_document.get("target") != plan_document["target"]:
        problems.append({"line": None, "problem": "Sheet target differs from the plan target"})
        return result({}), {}
    entries = sheet_document.get("entries")
    if not isinstance(entries, list):
        problems.append({"line": None, "problem": "Sheet has no entries list"})
        return result({}), {}
    wanted, seen = _wanted(plan_document), set()
    known = {item["line"] for item in plan_document["items"]}
    for entry in entries:
        line = entry.get("line") if isinstance(entry, dict) else None
        found = []
        if not isinstance(entry, dict) or not isinstance(line, str) or line not in known:
            problems.append({"line": line if isinstance(line, str) else None, "problem": "Unknown line id"})
            continue
        if line not in wanted:
            problems.append({"line": line, "problem": "Line is not a produce item that needs translation"})
            continue
        if line in seen:
            problems.append({"line": line, "problem": "Duplicate line"})
            continue
        seen.add(line)
        item = wanted[line]
        source = item["speech_source"]
        if entry.get("source") != source or entry.get("source_raw", item["text_source"]) != item["text_source"]:
            found.append("Source text differs from the plan; the sheet was built from another scan")
        target = entry.get("target")
        if not isinstance(target, str):
            found.append("Target must be a string")
        elif not target.strip():
            pending += 1
            if require_all:
                found.append("Target is empty")
            else:
                continue
        else:
            text = spoken.plain(target)
            if len(source.split()) > 3 and text.casefold() == source.casefold():
                found.append("Target is identical to the source")
            if spoken._TAG.search(target) or spoken._COLOUR.search(target):
                found.append("Target contains presentational markup; speech text must be plain")
            if Counter(PLACEHOLDER.findall(target)) != Counter(PLACEHOLDER.findall(source)):
                found.append("Placeholders differ from the source")
        if found:
            problems.extend({"line": line, "problem": reason} for reason in found)
            continue
        accepted[line] = target.strip()
        if len(source) >= 20 and not 0.4 <= len(accepted[line]) / len(source) <= 1.6:
            warnings.append({"line": line, "warning": "Target length differs a lot from the source length"})
        if _ending(source.rstrip()) != _ending(accepted[line]):
            warnings.append({"line": line, "warning": "Line-ending punctuation changed"})
        if target != target.strip():
            warnings.append({"line": line, "warning": "Target has leading or trailing whitespace"})
    return result(accepted), accepted


def check(plan_document, sheet_document, require_all=False):
    return _evaluate(plan_document, sheet_document, require_all)[0]


def apply(plan_document, sheet_document):
    report, accepted = _evaluate(plan_document, sheet_document, False)
    if report["problems"]:
        first = report["problems"][0]
        raise ValueError("Translation sheet rejected" + (" at line %s" % first["line"] if first["line"] else "") + ": " + first["problem"])
    document = copy.deepcopy(plan_document)
    for item in document["items"]:
        if item["line"] in accepted:
            item["text_target"] = accepted[item["line"]]
            item["speech_target"] = accepted[item["line"]]
            item["needs_translation"] = False
    for row in document["chapters"]:
        row["needs_translation"] = sum(1 for item in document["items"] if item["scene"] == row["chapter"] and item["needs_translation"])
    document["totals"]["needs_translation"] = sum(1 for item in document["items"] if item["needs_translation"])
    return document
