"""Scoped decision selection over a consumer's existing append-only ledger.

This module owns scope semantics; it does not create a second decision store.
"""
from __future__ import annotations


def applies(answer, row):
    scope = answer["scope"]
    if scope["kind"] == "entry":
        return row["id"] in scope["ids"]
    return row["source"] == scope["source"]


def effective(answers, row):
    selected = {}
    rank = {"project": 0, "term": 1, "entry": 2}
    for answer in answers:
        if answer.get("bible"):
            continue
        if applies(answer, row):
            previous = selected.get(answer["question_id"])
            if previous is None or rank[answer["scope"]["kind"]] >= rank[previous["scope"]["kind"]]:
                selected[answer["question_id"]] = answer
    return list(selected.values())
