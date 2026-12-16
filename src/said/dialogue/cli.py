"""Dialogue operations for the single SAID command line."""
from contextlib import nullcontext
from pathlib import Path
import sqlite3

from said.core.project import canonical_locale

from . import catalogue, query, readers, service, takes


def register(commands, operation):
    for action, description in {
        "extract": "Extract and verify installed dialogue text into the private cache",
        "verify": "Verify cached or installed text against dialogue fingerprints",
        "transcribe": "Run local ASR for lines with no known text in any language",
        "show": "Show one stable line and its occurrences",
        "who": "Resolve speakers for a line or scene",
        "query": "Project story occurrences within a local context budget",
        "binding": "Show the take manifest binding or verify a take manifest's occurrence pairs",
    }.items():
        child = operation(commands, action, description)
        source = child.add_mutually_exclusive_group(required=True)
        source.add_argument("--map", type=Path)
        source.add_argument("--pack", help="An installed dialogue pack ID")
        child.add_argument("--cut", help="Select a declared alternate cut")
        if action in {"extract", "verify", "transcribe", "show", "query"}:
            child.add_argument("--cache", type=Path, help="Override the user data cache location")
        if action in {"extract", "verify", "transcribe", "show"}:
            child.add_argument("--locale", action="append", help="Limit to this locale, repeatable")
        if action in {"extract", "verify", "transcribe", "query"}:
            child.add_argument("--scene", help="Process only occurrences in this scene")
        if action in {"extract", "verify"}:
            child.add_argument("--root", type=Path, help="Root of the local game or media installation")
            child.add_argument("--private-pack", type=Path, help="Optional offline private text pack")
            child.add_argument("--reader-plugin", action="append", help="Enable an installed trusted reader by ID")
        if action in {"transcribe", "verify"}:
            child.add_argument("--audio-root", type=Path, help="Root of locally owned audio")
        if action == "verify":
            child.add_argument("--progress-workspace", type=Path, help="Publish text-reference progress in a local workspace")
        if action == "transcribe":
            child.add_argument("--model", type=Path, help="Force a local Faster Whisper snapshot instead of the configured CPU ASR route")
            child.add_argument("--spoken-reference", action="store_true",
                               help="Read original PCM and cache timed ASR even when subtitles exist")
        if action == "show":
            child.add_argument("--line", required=True)
            child.add_argument("--spoken-reference", action="store_true",
                               help="Include private cached spoken references with timing")
        if action in {"show", "query"}:
            child.add_argument("--text", action="store_true", help="Include locally cached text")
        if action == "who":
            by = child.add_mutually_exclusive_group(required=True)
            by.add_argument("--line")
            by.add_argument("--scene")
            child.add_argument("--locale", default="en", help="Display label locale")
        if action == "query":
            child.add_argument("--line")
            child.add_argument("--locale")
            chapter = child.add_mutually_exclusive_group()
            chapter.add_argument("--chapter", help="Limit to occurrences explicitly linked to this chapter")
            chapter.add_argument("--chapter-independent", action="store_true",
                                 help="Limit to occurrences explicitly marked as independent of chapters")
            child.add_argument("--mission", help="Limit to this mission ID")
            child.add_argument("--episode", help="Limit to this episode ID")
            child.add_argument("--progress-workspace", type=Path, help="Publish chapter coverage in a local workspace")
            child.add_argument("--view", choices=query.VIEWS, default="timing")
            child.add_argument("--limit", type=int, default=20)
            child.add_argument("--max-tokens", type=int, default=3000)
            child.add_argument("--cursor")
            child.add_argument("--with-sources", action="store_true")
        if action == "binding":
            child.add_argument("--takes-header", type=Path)
            child.add_argument("--takes", type=Path)


def run(args):
    if args.pack:
        from said.core.packs import PackStore

        source = PackStore().open_dialogue(args.pack)
    else:
        source = nullcontext(args.map)
    with source as path:
        return _run(args, path)


def _run(args, path):
    locale = getattr(args, "locale", None)
    scene = getattr(args, "scene", None)
    line = getattr(args, "line", None)
    if args.command == "query" and args.progress_workspace is not None:
        catalogue.require(args.view == "coverage", "Query progress is available only for chapter coverage")
    if args.command == "who" or args.command == "query" and args.view in {"cast", "speaker_audit", "coverage"}:
        selected = set()
    elif locale:
        selected = {canonical_locale(value) for value in ([locale] if isinstance(locale, str) else locale)}
    elif args.command == "query":
        selected = {catalogue.read_json(path.read_bytes())["locales"][0]}
    else:
        selected = None
    only_pointer = args.command == "binding" and args.takes is None and args.takes_header is None
    if only_pointer:
        from .transport import check_index

        manifest = catalogue.read_json(path.read_bytes())
        check_index(manifest)
        cut = args.cut or manifest.get("reference_cut_id")
        catalogue.require(cut is None or cut == manifest.get("reference_cut_id")
                          or any(p["cut"] == cut for p in manifest.get("cuts", [])), "Unknown dialogue cut")
        from types import SimpleNamespace
        return takes.binding(SimpleNamespace(manifest=manifest, cut=cut))
    dialogue = catalogue.load(path, scene=scene, line=line, locales=selected, cut=args.cut)
    if scene:
        catalogue.require(scene in dialogue.manifest["scenes"], "Unknown scene")
    if line:
        catalogue.require(line in dialogue.lines, "Unknown dialogue line")
    if args.command == "binding":
        catalogue.require(args.takes_header is not None and args.takes is not None,
                          "Provide both --takes-header and --takes")
        return takes.validate(dialogue, catalogue.read_json(args.takes_header.read_bytes()), args.takes.read_bytes())
    if args.command == "who":
        if line:
            return dialogue.who(line, locale)
        return [{"line": key, **row}
                for key in dialogue.lines for row in dialogue.who(key, locale) if row["scene"] == scene]
    spoken_reference = getattr(args, "spoken_reference", False)
    if args.command == "show" and not (args.text or spoken_reference):
        return service.show(dialogue, None, line)
    if args.command == "query" and not args.text:
        result = _project(args, dialogue)
        if args.progress_workspace is not None:
            from said.ui.progress import CHAPTER_COVERAGE_STAGE
            from said.ui.stage_progress import StageProgress

            progress = StageProgress(args.progress_workspace, CHAPTER_COVERAGE_STAGE, "occurrences")
            catalogue.require(progress.status_path.resolve() != path.resolve(), "Use a separate progress receipt")
            with progress.tracking():
                progress.start(result["total"], done=result["classified"],
                               input_sha256=result["dialogue_map"]["shard_index_sha256"])
                progress.finish("partial" if result["unknown"] else "fresh")
        return result
    source = None
    if args.command in {"extract", "verify"}:
        registry = readers.enable_plugins(args.reader_plugin)
        if args.root is not None or args.private_pack is not None:
            source = readers.Sources(dialogue, args.root, args.private_pack, registry=registry)
    if args.command == "extract":
        catalogue.require(source is not None, "An installation root or private text pack is required")
    if scene and args.command in {"extract", "verify", "transcribe"}:
        from dataclasses import replace
        visible = {key: row for key, row in dialogue.lines.items()
                   if any(occ["scene"] == scene for occ in row["occurrences"])}
        if spoken_reference:
            visible = {key: {**row, "occurrences": [occ for occ in row["occurrences"] if occ["scene"] == scene]}
                       for key, row in visible.items()}
        dialogue = replace(dialogue, lines=visible)
    cache_path = args.cache or service.default_cache_path()
    try:
        with service.Cache(cache_path, readonly=args.command in {"verify", "show", "query"}) as cache:
            if args.command == "query":
                return _project(args, dialogue, cache)
            locales = locale or ()
            if args.command == "extract":
                return service.extract(dialogue, cache, source, locales)
            if args.command == "verify":
                progress = None
                if args.progress_workspace is not None:
                    from .verify_progress import VerificationProgress

                    progress = VerificationProgress(args.progress_workspace, source_roots=(args.root, args.audio_root))
                return service.verify(dialogue, cache, source, locales, audio_root=args.audio_root, progress=progress)
            if spoken_reference:
                from . import spoken_reference as spoken

                if args.command == "show":
                    return spoken.show(dialogue, cache, line, locales)
                catalogue.require(args.audio_root is not None, "An original audio root is required")
                try:
                    from .cascade import recognizer as configure
                    recognizer = configure(args.model)
                except (ImportError, OSError) as exc:
                    raise ValueError("A local ASR engine and model are required") from exc
                from .cascade import Cascade
                if isinstance(recognizer, Cascade):
                    with recognizer.resident():
                        return spoken.transcribe(dialogue, cache, recognizer, args.audio_root, locales)
                return spoken.transcribe(dialogue, cache, recognizer, args.audio_root, locales)
            if args.command == "transcribe":
                return service.transcribe(dialogue, cache, service.local_asr(args.audio_root, args.model), locales)
            return service.show(dialogue, cache, line, include_text=args.text, locales=locales)
    except sqlite3.Error:
        raise ValueError("Dialogue cache could not be opened or updated") from None


def _project(args, dialogue, cache=None):
    return query.project(dialogue, view=args.view, scene=args.scene, line=args.line, locale=args.locale,
                         limit=args.limit, max_tokens=args.max_tokens, cursor=args.cursor, include_text=args.text,
                         cache=cache, with_sources=args.with_sources, chapter=args.chapter, mission=args.mission,
                         episode=args.episode, chapter_independent=args.chapter_independent)
