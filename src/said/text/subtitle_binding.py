"""Opt-in verification of Conform cache sources against the installed cue locator."""
from __future__ import annotations

import re

from said.core.project import canonical_locale
from said.core.provenance import hash_bytes, hash_json
from said.dialogue import catalogue, readers, service, takes
from said.game.rage_subtitles import capture


def _capture(root, dialogue, sources, locale, ref, format_name, duration):
    table = dialogue.tables[ref["table"]]
    if format_name == "srt" and table["format"] == "srt":
        catalogue.require("stream" not in table, "Verified SRT requires a sidecar")
        catalogue.require("source_window" in ref, "SRT verification requires a declared native cue window")
    located = sources.locate(locale, ref)
    catalogue.require(located is not None, "Verified subtitle source is missing")
    path, reader, locator, projected = located
    catalogue.require(service.reference_issue(projected, ref) is None,
                      "Verified subtitle reference does not match the installed source")
    catalogue.require("kh" not in ref, "Verified subtitles require a native cue locator")
    asset = path.relative_to(root).as_posix()
    raw = getattr(reader, "raw", None)
    if format_name == "rage" and table["format"].startswith("x-"):
        catalogue.require(callable(raw), "RAGE verification requires a raw caption reader")
        return capture(reader, asset, locator, duration)
    if format_name == "srt" and table["format"] == "srt":
        catalogue.require(callable(raw), "SRT verification requires a lossless cue reader")
        catalogue.require(not locator[0] and re.fullmatch(r"[1-9][0-9]*", locator[1])
                          and projected.window is not None, "Verified SRT cue requires an ordinal and native window")
        text = raw(locator)
        catalogue.require(isinstance(text, str), "Lossless SRT cue payload is missing")
        return {"address": [asset, locator[1]], "encoding": "utf-8",
                "sha256": hash_bytes(text.encode("utf-8"))}
    raise ValueError("No verified subtitle adapter for the selected format and table")


def bind(map_path, root, *, cut=None, locale=None, clock=None, plugins=()):
    """Return a guard tied to a selected map, display scope and installed reader."""
    dialogue = catalogue.load(map_path, cut=cut)
    root = root.resolve(strict=True)
    catalogue.require(root.is_dir(), "Cue source root must be a directory")
    enabled = readers.enable_plugins(plugins)
    selected_locale = canonical_locale(locale) if locale is not None else None

    def verify(header, indexed_takes, cache_rows, format_name):
        takes.validate_indexed(dialogue, header, indexed_takes)
        registry = {**enabled, "srt": readers.lossless_srt} if format_name == "srt" else enabled
        sources = readers.Sources(dialogue, root, registry=registry)
        caption_locale = selected_locale or canonical_locale(header["target_locale"])
        facts = []
        for (line_id, occ), row in sorted(cache_rows.items()):
            line = dialogue.lines[line_id]
            occurrence = next(item for item in line["occurrences"] if item["id"] == occ)
            placements = [item for item in occurrence.get("subtitles", [])
                          if item["locale"] == caption_locale and item.get("clock") == clock]
            catalogue.require(len(placements) == 1, "Missing or ambiguous verified subtitle placement")
            placement = placements[0]
            ref = next(item for item in line["languages"][caption_locale]["texts"]
                       if item["id"] == placement["text_ref"])
            duration = placement["end_ms"] - placement["start_ms"]
            wanted = _capture(root, dialogue, sources, caption_locale, ref, format_name, duration)
            actual = row["source"]
            catalogue.require(actual["address"] == wanted["address"], "Subtitle address differs from verified locator")
            catalogue.require(actual["encoding"] == wanted["encoding"] and actual["sha256"] == wanted["sha256"],
                              "Subtitle raw bytes differ from verified cue")
            catalogue.require(actual.get("display_ms") == duration,
                              "Subtitle display duration differs from verified placement")
            facts.append([line_id, occ, ref["id"], wanted["address"], wanted["sha256"], duration])
        return hash_json({"dialogue_map": header["dialogue_map"], "locale": caption_locale,
                          "clock": clock, "format": format_name, "sources": facts})

    return verify
