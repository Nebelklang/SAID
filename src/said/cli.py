"""One command line for the shipped SAID functions."""
from __future__ import annotations
from said._display_copy import messages as _said_display_copy

import argparse
from importlib.util import find_spec
import json
from pathlib import Path
import platform
import sys

from said import __version__


def build_parser(*, include_private=True):
    parser = _SafeParser(prog="said", description="Local text, Bible, listening review and data packs")
    parser.add_argument("--version", action="version", version=__version__)
    groups = parser.add_subparsers(dest="group", required=True)

    def commands(group, description):
        return groups.add_parser(group, help=description).add_subparsers(dest="command", required=True)

    def operation(children, name, help, *, job=False):
        child = children.add_parser(name, help=help, description=help)
        if job:
            child.add_argument("--job", type=Path, required=True)
        return child

    drama = commands("drama", "Local Drama 3 speech")
    for action in ("preview", "benchmark"):
        child = operation(drama, action, "Render a local Drama 3 speech sample")
        child.add_argument("--model", type=Path, required=True)
        child.add_argument("--text", required=action == "preview", default="Hello from the local studio.")
        child.add_argument("--seconds", type=float, default=8)
        child.add_argument("--threads", type=int, default=4)
        child.add_argument("--backend", choices=("cpu", "cuda", "metal", "hip", "vulkan"), default="cpu")
        if action == "preview":
            child.add_argument("--out", type=Path, required=True)

    def browser_options(child):
        from said.ui.locales import interface_language_options
        child.add_argument("--port", type=int, help="Local interface port. Use 0 for an available port.")
        child.add_argument("--no-open", action="store_true", default=None, help="Print the local address without opening the browser.")
        child.add_argument("--lang", choices=interface_language_options(),
                           help="Interface language. Auto uses the browser language.")

    def drama_preview_options(child, *, download=False):
        drama = child.add_argument_group("local Drama 3 preview")
        drama.add_argument("--drama3-runtime", type=Path)
        drama.add_argument("--drama3-spec", type=Path)
        drama.add_argument("--drama3-cache", type=Path)
        drama.add_argument("--drama3-installed-model", type=Path)
        if download:
            drama.add_argument("--download-drama3", action="store_true",
                               help="Provision the pinned Drama 3 Q4 package if it is missing.")

    if include_private and find_spec("game_dubbing_pipeline") is not None:
        media = commands("media", "Verify and remux local episode media")
        from game_dubbing_pipeline.episode import mkvtools

        mkvtools.register(media, operation)
        child = operation(media, "normalize-mkv", "Expand Matroska frame compression into a new verified MKV")
        child.add_argument("source", type=Path)
        child.add_argument("--out", type=Path, required=True)
        child.set_defaults(_private_handler=_media_audio)
        child = operation(media, "check-links", "Check Matroska links in the supplied set, without opening neighbors")
        child.add_argument("sources", nargs="+", type=Path)
        child.set_defaults(_private_handler=_media_audio)
        child = operation(media, "add-linked", "Add one lossless master per linked MKV in a new directory")
        child.add_argument("--part", type=Path, action="append", nargs=2, required=True, metavar=("MKV", "MASTER"))
        child.add_argument("--language", default=_said_display_copy['media.matroska_default_tag_1'])
        child.add_argument("--out", type=Path, required=True)
        child.set_defaults(_private_handler=_media_audio)
        for name, description in (
            ("replace-audio", "Replace one track from a lossless master and verify before release"),
            ("add-audio", "Keep all original tracks and add a verified lossless default dub at time zero"),
        ):
            child = operation(media, name, description)
            child.add_argument("source", type=Path)
            child.add_argument("master", type=Path)
            child.add_argument("--out", type=Path, required=True, help="New .mkv or .mp4 matching the original container")
            child.add_argument("--source-sha256", help="Expected source hash, together with --master-sha256")
            child.add_argument("--master-sha256", help="Expected master hash, together with --source-sha256")
            if name == "replace-audio":
                child.add_argument("--index", type=int, required=True, help="Absolute ffprobe stream index")
                child.add_argument("--start", help="Verified audible start in exact seconds, required for lossy sources")
            else:
                child.add_argument("--language", help="Optional three-letter language code of the new dub")
            child.set_defaults(_private_handler=_media_audio)

    text = commands("text", "Localize JSON and LOCRES text")
    child = operation(text, "init", "Create or resume a text job", job=True)
    child.add_argument("--source", type=Path, required=True)
    child.add_argument("--format", choices=["json", "locres"], required=True)
    child.add_argument("--source-language", required=True)
    child.add_argument("--target-language", required=True)
    child.add_argument("--reference", type=Path)
    child.add_argument("--profile", choices=["generic", "unreal", "unity", "printf"])
    child.add_argument("--serve", action="store_true", help="Open the initialized text workspace in the local interface.")
    browser_options(child)
    drama_preview_options(child, download=True)
    operation(text, "status", "Show progress, questions and rework", job=True)
    child = operation(text, "brief", "Read a bounded text briefing and its context", job=True)
    child.add_argument("--limit", type=int, default=20)
    child.add_argument("--full", action="store_true", help="Show the full diagnostic view")
    child.add_argument("--question-limit", type=int)
    child.add_argument("--question-offset", type=int, default=0)
    child = operation(text, "answer", "Record a scoped answer", job=True)
    child.add_argument("--question", required=True)
    child.add_argument("--value", required=True)
    child.add_argument("--scope", choices=["project", "term", "entry"], required=True)
    child.add_argument("--ids", nargs="+")
    child.add_argument("--by", required=True)
    child = operation(text, "accept", "Validate and store supplied translations", job=True)
    child.add_argument("--file", type=Path, required=True)
    child.add_argument("--by", required=True)
    child.add_argument("--context-receipt", type=Path, help="Bind applied context receipts by unit ID")
    child = operation(text, "check", "Validate accepted entries and report missing translations", job=True)
    child.add_argument("--require-complete", action="store_true", help="Fail if any entry has no accepted translation")
    child.add_argument("--retranslate", action="store_true", help="Require complete coverage and flag copied wording or altered color codes for review")
    child = operation(text, "export", "Export without overwriting an existing file", job=True)
    child.add_argument("--output", type=Path, required=True)
    child.add_argument("--require-complete", action="store_true",
                       help="Require every entry and current context where a project Bible is active")
    child.add_argument("--require-current-context", action="store_true",
                       help="Require a current accepted context receipt for each accepted translation")
    child.add_argument("--check-id", help="Require a matching successful strict check and complete export")
    operation(text, "migrate", "Explicitly migrate a stored legacy text job", job=True)
    child = operation(text, "subtitle-limits", "Measure observed limits in a local official subtitle catalogue")
    child.add_argument("--catalogue", type=Path, required=True)
    for name in ("conform", "verify-conform"):
        child = operation(text, name, "Create or verify an occurrence-bound subtitle overlay bundle")
        child.add_argument("--take-manifest", type=Path, required=True)
        child.add_argument("--cache", type=Path, required=True)
        child.add_argument("--limits", type=Path, required=True)
        child.add_argument("--output", type=Path, required=True)
        child.add_argument("--cue-map", type=Path, help="Verify occurrences against this dialogue map")
        child.add_argument("--cue-root", type=Path, help="Installation root for verified cue readback")
        child.add_argument("--cue-cut", help="Selected dialogue cut")
        child.add_argument("--cue-locale", help="Caption locale; defaults to the take manifest target locale")
        child.add_argument("--cue-clock", help="Display clock; omit for placements without a clock label")
        child.add_argument("--reader-plugin", action="append", help="Enable an installed trusted cue reader by ID")

    bible = commands("bible", "Manage versioned media context and decisions")
    child = operation(bible, "import", "Install versioned context or a layered bundle", job=True)
    child.add_argument("--file", type=Path, required=True)
    child.add_argument("--catalogue", action="store_true",
                       help="Read parent ID strings as catalogue edges bound to the parent revisions in this file")
    child = operation(bible, "decide", "Record or revise a localization decision", job=True)
    child.add_argument("--file", type=Path, required=True)
    child.add_argument("--by", required=True)
    child.add_argument("--verify-pack-source", action="store_true",
                       help="Verify the cited register entry in the installed pack store")
    child = operation(bible, "review", "Show units affected by context changes", job=True)
    child.add_argument("--include-context", action="store_true",
                       help="Include current resolved context for affected units")
    child = operation(bible, "apply", "Reapply an exact decision to explicit units", job=True)
    child.add_argument("--ids", nargs="+", required=True)
    child.add_argument("--by", required=True)

    review = commands("review", "Compare externally supplied listening files")
    for name in ("serve", "state", "export"):
        child = operation(review, name, {"serve": "Serve the local review interface", "state": "Show durable review progress", "export": "Export observations with artifact bindings"}[name])
        child.add_argument("--root", type=Path, action="append", required=True)
        child.add_argument("--output", type=Path)
        if name == "serve":
            child.add_argument("--port", type=int, default=8765)

    child = operation(review, "verify-mix", "Check protected audio through a dialogue replacement")
    for option in ("original-mix", "original-dialogue", "localized-mix", "replacement-dialogue"):
        child.add_argument("--" + option, type=Path, required=True)

    child = operation(review, "verify-dialogue-spatial", "Compare speaker-channel movement of aligned dialogue stems")
    for role in ("original-dialogue", "replacement-dialogue"):
        child.add_argument("--" + role, type=Path, required=True)
        child.add_argument("--" + role + "-sha256", required=True, help="Expected file SHA-256 from the stem evidence")
    child.add_argument("--start-sample", type=int, required=True, help="Common start on the verified timeline")
    child.add_argument("--max-distance", type=float, required=True, help="Maximum accepted per-window distance in [0, 1]")
    child.add_argument("--window-samples", type=int, help="Window size in frames (default: nearest to 20 ms)")
    child.add_argument("--confirm-stereo-lr", action="store_true",
                       help="Use independently confirmed left/right order for a two-channel WAV without a mask")

    ui = commands("ui", "Open the local workspace interface")
    from said.core import capabilities
    child = operation(ui, "serve", "Serve the workspace interface on IPv4 loopback")
    capabilities.options(child)
    child.add_argument("--project", type=Path, action="append", default=[])
    child.add_argument("--review-root", type=Path, action="append", default=[])
    child.add_argument("--texture", type=Path, nargs=2, metavar=("IMAGE", "TRANSLATIONS"),
                       help="Bind one local image and a source-to-target JSON file for CPU preview")
    child.add_argument("--texture-language", default="de")
    child.add_argument("--texture-models", type=Path, help="Local PP-OCRv6 directory")
    child.add_argument("--texture-font", type=Path, help="Optional local font")
    child.add_argument("--texture-layout", type=Path, help="Optional local layout bound to the source SHA-256")
    child.add_argument("--disc", type=Path, help="Register one local game disc image for selective import")
    child.add_argument("--disc-output", type=Path, help="Parent for new, private disc import folders")
    child.add_argument("--media", type=Path,
                       help="Preview tracks of one local MKV or MP4 for a new film or episode project")
    child.add_argument("--game", type=Path, action="append", default=[],
                       help="Show a game install folder read-only; it is never written or registered as a workspace")
    child.add_argument("--library", type=Path, metavar="DIR",
                       help="Show every sub-folder of this folder as a game, links and junctions to folders included; each is scanned "
                            "when opened or by Scan all in the page (at most 200)")
    child.add_argument("--voice-models", type=Path, action="append", default=[], metavar="DIR",
                       help="Folder of voice models for the cast proposal of the game map; only names are listed (repeatable)")
    child.add_argument("--work-dir", type=Path, metavar="DIR",
                       help="Existing folder outside the games where the interface writes chapter work packages and mod archives")
    browser_options(child)
    child.set_defaults(port=None, no_open=False, lang="auto")
    child.add_argument("--read-only", action="store_true")
    child.add_argument("--discovery-port", type=int, help="Link to an already-running local Discovery service")
    child.add_argument("--assistant-config", type=Path, help="Bind a registered project to local chat providers")
    child.add_argument("--create-project", nargs=5, action="append",
                       metavar=("JOB", "SOURCE", "FORMAT", "SOURCE_LANGUAGE", "TARGET_LANGUAGE"),
                       help="Bind one local text project for browser confirmation. Format is json or locres.")
    drama_preview_options(child)
    operation(ui, "status", "Check whether the local workspace interface is running")

    inbox = commands("inbox", "Read or answer local review requests")
    for name in ("add", "status", "show", "answer", "dry-run", "wait", "mcp"):
        child = operation(inbox, name, f"Run the inbox {name} operation")
        roots = child.add_mutually_exclusive_group(required=True)
        roots.add_argument("--project", type=Path)
        roots.add_argument("--review-root", type=Path)
        if name in {"show", "answer", "dry-run", "wait"}:
            child.add_argument("--id", required=True)
        if name in {"add", "answer", "dry-run"}:
            child.add_argument("--file", type=Path, required=True)
        if name == "wait":
            child.add_argument("--since", required=True)
            child.add_argument("--timeout", type=float, default=60)

    game = commands("game", "Validate game profiles and package private game overlays")
    child = operation(game, "texture", "Analyse lettering and preview reversible local texture translation")
    child.add_argument("--image", type=Path, required=True)
    child.add_argument("--output", type=Path, required=True, help="New directory for reversible layers and measurements")
    child.add_argument("--models", type=Path, help="PP-OCRv6 directory or SAID_TEXTURE_MODELS")
    child.add_argument("--language", default="de")
    child.add_argument("--font", type=Path)
    child.add_argument("--assistant", type=Path, help="Trusted local SAID project configuration")
    child.add_argument("--provider", help="Local vision provider ID from --assistant")
    child.add_argument("--translations", type=Path, help="Optional JSON object mapping source lines to target lines")
    child.add_argument("--svg", action="store_true", help="Export a self-contained layered SVG for a verified preview")
    child.add_argument("--layout", type=Path, help="Local region corrections pinned to the original texture SHA-256")
    profile = game.add_parser("profile", help="Game profile schema and templates").add_subparsers(dest="action", required=True)
    child = operation(profile, "validate", "Validate a structural profile")
    child.add_argument("--file", type=Path, required=True)
    operation(profile, "schema", "Print the game profile schema")
    child = operation(profile, "template", "Print a shipped synthetic profile or template")
    child.add_argument("--name", choices=["synthetic-demo", "unreal-locres-template"], required=True)
    child = operation(profile, "draft", "Draft an unverified profile from measurements of a game install folder")
    child.add_argument("--root", type=Path, required=True)
    child.add_argument("--title", help="Display title; defaults to the folder name")
    child.add_argument("--out", type=Path, help="Write the draft as JSON outside the game folder instead of printing it")
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")
    child = operation(game, "survey", "Read-only census of a game install folder")
    child.add_argument("--root", type=Path, required=True)
    child = operation(game, "wwise", "Review or export localized fixed-length PCM16 voices in a Wwise bank")
    child.add_argument("--bank", type=Path, required=True)
    child.add_argument("--info", type=Path, required=True, help="Matching SoundBanksInfo.xml or SoundBanksInfo.json")
    child.add_argument("--replace", action="append", default=[], metavar="ID=voice.wav")
    child.add_argument("--adapt-wav", action="store_true", help="Allow PCM16 target conversion without trimming")
    child.add_argument("--revision", help="SHA-256 of the reviewed selection")
    child.add_argument("--out", type=Path, help="New .bnk outside the input tree")
    child.add_argument("--offset", type=int, default=0)
    child.add_argument("--limit", type=int, default=100)
    child.add_argument("--query", default="", help="Exact media ID, or part of a media or event name")
    child = operation(game, "dash2", "List verified demo XA channels or build a local D2XP sector patch")
    child.add_argument("--cue", type=Path, required=True)
    child.add_argument("--studio", type=Path, help="Local DASH2-Studio root with the pinned XA codec")
    child.add_argument("--plan", type=Path, help="Hash-bound channel and replacement WAV plan")
    child.add_argument("--out", type=Path, help="New .d2xp outside the source folder")
    child = operation(game, "iostore", "List, extract or pack selected unprotected IoStore chunks")
    child.add_argument("--toc", type=Path, required=True)
    child.add_argument("--chunk", action="append", default=[], help="24 hex digits, repeat to select")
    child.add_argument("--out", type=Path, help="New folder for extracted chunks or the verified pair")
    child.add_argument("--work", type=Path, help="Previously extracted work folder with edited chunks")
    child.add_argument("--retoc", type=Path, help="Pinned local retoc executable for packing")
    child.add_argument("--offset", type=int, default=0)
    child.add_argument("--limit", type=int, default=100)
    child = operation(game, "adapters", "List optional container adapters and how to install them")
    child.add_argument("--install", help="Install the pinned requirement of one adapter by ID")
    child = operation(game, "assets", "List text and audio assets of supported containers without modifying the install")
    child.add_argument("--root", type=Path, required=True)
    child.add_argument("--kind", choices=["text", "audio"], action="append", default=[])
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")
    child = operation(game, "text", "Write one text asset as UTF-8 outside the game folder")
    child.add_argument("--root", type=Path, required=True)
    child.add_argument("--asset", required=True)
    child.add_argument("--out", type=Path, required=True)
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")
    child = operation(game, "evidence", "Collect candidate line, scene and variant claims for audio assets from cheap evidence")
    child.add_argument("--root", type=Path, required=True)
    child.add_argument("--max-cost", type=int, default=2, help="Skip providers costing more (1 = file names, 5 = heavy)")
    child.add_argument("--provider", action="append", default=[], help="Run only this provider ID (repeatable)")
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")
    child = operation(game, "lines", "Index dialogue lines of a game install: scenes, speakers, audio presence")
    child.add_argument("--root", type=Path, required=True)
    child.add_argument("--scene", help="Only lines of this scene")
    child.add_argument("--speaker", help="Only lines of this speaker")
    child.add_argument("--voiced", choices=["yes", "no"], help="Only lines with (yes) or without (no) audio")
    child.add_argument("--category", choices=["dialogue", "interface", "direction"],
                       help="Only spoken dialogue, only menu and system text, or only stage directions")
    child.add_argument("--after", help="Continue after this line ID")
    child.add_argument("--limit", type=int, default=200, help="Lines per page (1-1000)")
    child.add_argument("--summary", action="store_true", help="Omit the page of lines")
    child.add_argument("--max-cost", type=int, default=2, help="Skip providers costing more (1 = file names, 5 = heavy)")
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")

    child = operation(game, "cast", "Propose which local voice model could voice which speaker, from names only")
    child.add_argument("root", type=Path)
    child.add_argument("--models", action="append", required=True, metavar="DIR",
                       help="Folder of voice models, searched three levels deep by name; files are never opened (repeatable)")
    child.add_argument("--language", help="Prefer models of this language code, for example de")
    child.add_argument("--max-cost", type=int, default=2, help="Skip providers costing more (1 = file names, 5 = heavy)")
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")

    child = operation(game, "plan", "Plan what a dub into a target language needs, line by line and grouped into chapters")
    child.add_argument("root", type=Path)
    child.add_argument("--target", required=True, help="Language code to dub into, for example de")
    child.add_argument("--mode", choices=["auto", "replace", "complete", "new"], default="auto",
                       help="Redo every line (replace), only lines without target audio (complete), or decide from the scan (auto)")
    child.add_argument("--models", action="append", metavar="DIR",
                       help="Folder of voice models; names the best voice per speaker, files are never opened (repeatable)")
    child.add_argument("--include-interface", action="store_true", help="Also plan menu and system text")
    child.add_argument("--outline", type=Path, help="JSON story outline (see game outline): chapters come in story order")
    child.add_argument("--chapter", help="Only items of this chapter (scene)")
    child.add_argument("--action", choices=["keep", "produce"], help="Only items to keep or to produce")
    child.add_argument("--after", help="Continue after this line ID")
    child.add_argument("--limit", type=int, default=200, help="Items per page (1-1000)")
    child.add_argument("--summary", action="store_true", help="Omit the page of items")
    child.add_argument("--max-cost", type=int, default=2, help="Skip providers costing more (1 = file names, 5 = heavy)")
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")

    child = operation(game, "package", "Export the clips, texts and delivery targets of one chapter into a work package outside the game")
    child.add_argument("root", type=Path)
    child.add_argument("--target", required=True, help="Language code to dub into, for example de")
    child.add_argument("--out", type=Path, required=True, help="New folder for the package; must not exist and must be outside the game")
    child.add_argument("--chapter", help="Only items of this chapter (scene)")
    child.add_argument("--mode", choices=["auto", "replace", "complete", "new"], default="auto",
                       help="Redo every line (replace), only lines without target audio (complete), or decide from the scan (auto)")
    child.add_argument("--models", action="append", metavar="DIR",
                       help="Folder of voice models; names the best voice per speaker, files are never opened (repeatable)")
    child.add_argument("--translations", type=Path, help="Filled translation sheet to apply to the plan before exporting")
    child.add_argument("--outline", type=Path, help="JSON story outline (see game outline): the package records the story chapter")
    child.add_argument("--include-interface", action="store_true", help="Also plan menu and system text")
    child.add_argument("--max-cost", type=int, default=2, help="Skip providers costing more (1 = file names, 5 = heavy)")
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")

    translation = game.add_parser("translation", help="Translation sheet for lines without target-language text").add_subparsers(dest="action", required=True)
    for name, help in (("sheet", "Write a sheet of the lines that need target-language text; SAID does not translate"),
                       ("check", "Check a filled translation sheet against the plan")):
        child = operation(translation, name, help)
        child.add_argument("root", type=Path)
        child.add_argument("--target", required=True, help="Language code to dub into, for example de")
        if name == "sheet":
            child.add_argument("--out", type=Path, required=True, help="New JSON file for the sheet; must not exist and must be outside the game")
            child.add_argument("--chapter", help="Only lines of this chapter (scene)")
            child.add_argument("--context", type=int, default=2, help="Neighbouring lines shown per entry (0-5)")
        else:
            child.add_argument("--sheet", type=Path, required=True, help="Filled sheet to check")
            child.add_argument("--require-all", action="store_true", help="Treat empty targets as problems")
        child.add_argument("--mode", choices=["auto", "replace", "complete", "new"], default="auto",
                           help="Redo every line (replace), only lines without target audio (complete), or decide from the scan (auto)")
        child.add_argument("--models", action="append", metavar="DIR",
                           help="Folder of voice models; names the best voice per speaker, files are never opened (repeatable)")
        child.add_argument("--include-interface", action="store_true", help="Also plan menu and system text")
        child.add_argument("--max-cost", type=int, default=2, help="Skip providers costing more (1 = file names, 5 = heavy)")
        child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")

    child = operation(game, "timeline", "Place the lines of a game on a playthrough by aligning them with an existing transcript; candidates only")
    child.add_argument("root", type=Path)
    child.add_argument("--transcript", type=Path, required=True, help="JSON transcript of a playthrough: segments with start, end (seconds) and text")
    child.add_argument("--language", help="Language code of the text to match, for example en (default: the primary text)")
    child.add_argument("--min-score", type=float, default=0.72, help="Lowest similarity of a match (0-1)")
    child.add_argument("--summary", action="store_true", help="Omit the matched lines")
    child.add_argument("--max-cost", type=int, default=2, help="Skip providers costing more (1 = file names, 5 = heavy)")
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")

    child = operation(game, "outline", "Bind the scenes of a game to the chapters of a story outline you supply; candidates only")
    child.add_argument("root", type=Path)
    child.add_argument("--outline", type=Path, required=True,
                       help="JSON outline: chapters in story order with title and optional summary, characters, places, keywords, quotes")
    child.add_argument("--language", help="Language code of the text to match, for example en (default: the primary text)")
    child.add_argument("--min-score", type=float, default=0.2, help="Lowest score of a scene to be assigned to a chapter (0-1)")
    child.add_argument("--summary", action="store_true", help="Omit evidence and candidates; keep scene names")
    child.add_argument("--max-cost", type=int, default=2, help="Skip providers costing more (1 = file names, 5 = heavy)")
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")

    child = operation(game, "library", "Tabulate what SAID finds in each game install of a folder: lines, voice, unread formats")
    child.add_argument("root", type=Path, help="Folder with one sub-folder per game")
    child.add_argument("--limit", type=int, default=200, help="Most games to scan (the rest are listed as skipped)")
    child.add_argument("--seconds-per-game", type=int, default=120, help="Time budget of one game; a slower game is reported as failed")
    child.add_argument("--follow-links", action="store_true",
                       help="Also scan sub-folders that are links or junctions to a folder (links inside a game are never followed)")
    child.add_argument("--application", action="append", default=[], metavar="NAME",
                       help="Folder name to list as an application, not a game (repeatable, case-insensitive; beats the rules)")
    child.add_argument("--game-folder", action="append", default=[], metavar="NAME",
                       help="Folder name to list as a game even if it looks like an application (repeatable)")
    child.add_argument("--no-auto-install", action="store_true", help="Do not install missing adapter libraries")

    child = operation(game, "mod", "Build a mod archive from the finished takes of a work package; never touches a game")
    child.add_argument("package", type=Path)
    child.add_argument("--out", type=Path, required=True, help="New .pk3, .zip, Godot .pck, Unreal .pak or Unity .bundle file")
    child.add_argument("--adapt-wav", action="store_true", help="Adapt replacement WAVs to original mono or stereo PCM16 in native PAK/PCK exports")
    child.add_argument("--unreal-base", type=Path, help="Original Unreal PAK for a raw PCM voice overlay")
    child.add_argument("--unity-map", type=Path, help="Local address map for a standalone Unity audio bundle")
    child.add_argument("--godot-base", type=Path, help="Original Godot PCK for a raw audio overlay (full SDK)")
    child.add_argument("--allow-extension-change", action="store_true",
                       help="Name a member after the take's extension when it differs from the game file (no conversion is done)")

    if include_private and find_spec("said.game._local_cli") is not None:
        from said.game import _local_cli

        _local_cli.register(game, operation)

    from said.core.pack_catalog import SELECT_KINDS

    def pack_source(parser):
        parser.add_argument("--source", default=argparse.SUPPRESS, metavar="DIR_OR_HTTPS_URL")
        parser.add_argument("--sha256", default=argparse.SUPPRESS, help="Expected SHA-256 of SHA256SUMS")
        parser.add_argument("--public-key", default=argparse.SUPPRESS, metavar="HEX",
                            help="Ed25519 public key for SHA256SUMS.sig")

    pack_group = groups.add_parser("packs", help="Manage data packs")
    pack_source(pack_group)
    packs = pack_group.add_subparsers(dest="command", required=True)
    operation(packs, "list", "List installed packs")
    child = operation(packs, "find", "Search the catalog")
    pack_source(child)
    child.add_argument("query")
    child.add_argument("--kind", choices=SELECT_KINDS, action="append", default=[])
    child = operation(packs, "install", "Install packs and their parents")
    pack_source(child)
    child.add_argument("ids", nargs="*")
    child.add_argument("--kind", choices=SELECT_KINDS, action="append", default=[])
    child.add_argument("--keep-snapshots", action="store_true", help="Move superseded snapshots to local history")
    child = operation(packs, "update", "Refresh the selection")
    pack_source(child)
    child.add_argument("--keep-snapshots", action="store_true", help="Move superseded snapshots to local history")
    operation(packs, "verify", "Verify installed files")
    operation(packs, "rollback", "Activate the previous verified selection")
    child = operation(packs, "remove", "Remove an installed pack")
    child.add_argument("id")
    child = operation(packs, "import-private", "Install a local private build and its title profile")
    child.add_argument("id")
    child.add_argument("--private-source", required=True)
    child.add_argument("--sha256", default=argparse.SUPPRESS, metavar="HEX")
    child = operation(packs, "open-private-take", "Open one verified WAV for an installed private build")
    child.add_argument("id")
    child.add_argument("--source-root", required=True, type=Path)

    from said.dialogue import cli as dialogue_cli
    dialogue_cli.register(commands("dialogue", "Recover dialogue text and resolve speakers"), operation)

    from said.project import cli as project_cli
    project_cli.register(commands("project", "Read workstation project files through optional readers"), operation)

    tools = commands("capabilities", "Read-only registered metadata functions")
    for action in ("list", "run", "automate"):
        child = operation(tools, action, "Inspect or run metadata capabilities")
        capabilities.options(child, required=True)
        if action == "run":
            child.add_argument("--id", required=True)
            child.add_argument("--inputs", default="{}")
            child.add_argument("--output-file", type=Path, help="Publish binary output to a new file only")
        if action == "automate":
            child.add_argument("--steps", required=True)

    mcp = commands("mcp", "Serve the read-only game-map tools to AI agents over MCP")
    child = operation(mcp, "serve", "Serve read-only game-map tools as an MCP server on stdio")
    capabilities.options(child)
    child.add_argument("--root", type=Path, action="append", default=[], metavar="DIR",
                       help="Only accept path arguments inside this folder (repeatable)")

    agent = commands("agent", "Inspect and validate the shipped agent interface")
    child = operation(agent, "check", "Check contract, actual parser and skills")
    child.add_argument("--root", type=Path)
    child = operation(agent, "mirror", "Mirror canonical skills into local agent folders")
    child.add_argument("--root", type=Path, default=Path.cwd())
    child = operation(agent, "operations", "Print the shipped operation contract")
    view = child.add_mutually_exclusive_group()
    view.add_argument("--command", dest="command_name", help="Show arguments for one command, such as text brief")
    view.add_argument("--workflow", choices=["profile-text"], help="Print ordered arguments and checks without executing them")
    operation(agent, "languages", "Show language support and its limits")
    child = operation(agent, "lint-language", "Check the English convention outside locale folders")
    child.add_argument("--root", type=Path, required=True)
    operation(groups, "doctor", "Check the interpreter environment without inspecting project paths")
    return parser


def _json(path):
    from .core.capabilities import decode
    return decode(Path(path).read_text(encoding="utf-8-sig"))


def _drama_model_provider(args, *, serving):
    runtime = getattr(args, "drama3_runtime", None)
    spec = getattr(args, "drama3_spec", None)
    cache = getattr(args, "drama3_cache", None)
    installed = getattr(args, "drama3_installed_model", None)
    download = getattr(args, "download_drama3", False)
    if not download and all(path is None for path in (runtime, spec, cache, installed)):
        return None
    if not serving or any(path is None for path in (runtime, spec, cache)):
        flags = "--drama3-runtime, --drama3-spec and --drama3-cache"
        raise ValueError(f"Drama 3 requires {flags}" if serving else f"Drama 3 requires --serve, {flags}")

    from said.core.model_readiness import AlphaModelReadiness

    return AlphaModelReadiness(cache, runtime, spec, installed_model=installed, allow_download=download)


def _serve_ui(args, *, initialized=None, model_provider=None):
    from said.ui.commands import serve

    if model_provider is None:
        return serve(args, initialized=initialized)

    return serve(args, initialized=initialized, model_status_provider=model_provider)


def _media_audio(args):
    from contextlib import redirect_stdout
    from fractions import Fraction

    from game_dubbing_pipeline.episode import tool_paths
    from game_dubbing_pipeline.episode.remux import add_dub, replace_audio

    from game_dubbing_pipeline.episode import linked

    if args.command == "check-links":
        return linked.inspect_links(args.sources)
    if args.command == "normalize-mkv":
        from game_dubbing_pipeline.episode.normalize_mkv import normalize

        return normalize(tool_paths(), args.source, args.out)
    language = getattr(args, "language", None)
    if language is not None and not (len(language) == 3 and language.isascii() and language.isalpha()):
        raise ValueError("Expected three-letter language code")
    if args.command == "add-linked":
        with redirect_stdout(sys.stderr):
            return linked.add_linked(tool_paths(), args.part, args.out, language.lower())
    pins = (args.source_sha256, args.master_sha256)
    if (pins[0] is None) != (pins[1] is None):
        raise ValueError("Provide both expected SHA-256 values or neither")
    pins = pins if pins[0] is not None else None
    if args.command == "add-audio":
        with redirect_stdout(sys.stderr):
            return add_dub(tool_paths(), args.source, args.master, args.out, video=None,
                           language=language.lower() if language is not None else None, title="Dub", versioned=False, pins=pins,
                           lossless=True)
    try:
        start = Fraction(args.start) if args.start is not None else None
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError("Invalid exact start time") from exc
    with redirect_stdout(sys.stderr):
        return replace_audio(tool_paths(), args.source, args.master, args.out, index=args.index,
                             audible_start=start, pins=pins)


def dispatch(args):
    if args.group == "drama":
        import base64
        from said.native.runtime import render
        result = render(args.model, args.text, seconds=args.seconds, backend=args.backend, threads=args.threads)
        payload = result.pop("audio")
        if args.command == "preview":
            with args.out.open("xb") as target:
                target.write(base64.b64decode(payload))
        return result
    if args.group == "capabilities":
        from said.core import capabilities
        return capabilities.dispatch(args)
    if handler := getattr(args, "_private_handler", None):
        return handler(args)
    if args.group == "text":
        if args.command in {"subtitle-limits", "conform", "verify-conform"}:
            from said.text import subtitle_plan

            if args.command == "subtitle-limits":
                return subtitle_plan.measure_catalogue(args.catalogue)
            cue_guard = None
            if (args.cue_map is not None or args.cue_root is not None or args.cue_cut
                    or args.cue_locale or args.cue_clock or args.reader_plugin):
                if args.cue_map is None or args.cue_root is None:
                    raise ValueError("Cue verification requires --cue-map and --cue-root")
                from said.text import subtitle_binding

                cue_guard = subtitle_binding.bind(args.cue_map, args.cue_root, cut=args.cue_cut,
                                                  locale=args.cue_locale, clock=args.cue_clock,
                                                  plugins=args.reader_plugin or ())
            return subtitle_plan.run(args.take_manifest, args.cache, args.limits, args.output,
                                     verify=args.command == "verify-conform", cue_guard=cue_guard)
        from said.text import job
        if args.command == "init":
            if not args.serve and any(option is not None for option in (args.port, args.no_open, args.lang)):
                raise ValueError("--port, --no-open and --lang require --serve with text init")
            if args.port is not None and not 0 <= args.port <= 65535:
                raise ValueError("Port must be between 0 and 65535")
            model_provider = _drama_model_provider(args, serving=args.serve)
            initialized = job.create_job(args.job, args.source, args.format, args.source_language,
                                         args.target_language, args.reference, args.profile)
            if args.serve:
                return _serve_ui(args, initialized=initialized, model_provider=model_provider)
            return initialized
        if args.command == "status":
            return job.status(args.job)
        if args.command == "brief":
            return job.briefing(args.job, args.limit, compact=not args.full,
                                question_limit=args.question_limit, question_offset=args.question_offset)
        if args.command == "answer":
            scope = {"kind": args.scope}
            if args.ids:
                scope["ids"] = args.ids
            return job.answer(args.job, args.question, args.value, scope, args.by)
        if args.command == "accept":
            context_receipts = _json(args.context_receipt) if args.context_receipt else None
            if args.context_receipt and not isinstance(context_receipts, dict):
                raise ValueError("Context receipts must be an object keyed by unit ID")
            return job.accept(args.job, _json(args.file), args.by, context_receipts=context_receipts)
        if args.command == "check":
            return job.checked_state(args.job, require_complete=args.require_complete or args.retranslate, retranslate=args.retranslate)
        if args.command == "export":
            return job.export(args.job, args.output, require_current_context=args.require_current_context,
                              require_ready=args.require_complete, check_id=args.check_id)
        if args.command == "migrate":
            return job.migrate_job(args.job)
    if args.group == "bible":
        from said.core import bible
        from said.text import job
        if args.command == "import":
            return bible.install(args.job, _json(args.file), consumer=job, catalogue=args.catalogue)
        if args.command == "decide":
            return bible.decide(args.job, _json(args.file), args.by, consumer=job,
                                verify_pack_source=args.verify_pack_source)
        if args.command == "review":
            return bible.review(args.job, consumer=job, include_context=args.include_context)
        return bible.reapply(args.job, args.ids, args.by, consumer=job)
    if args.group == "review":
        if args.command == "verify-mix":
            from said.review.mix import verify

            return verify(args.original_mix, args.original_dialogue, args.localized_mix, args.replacement_dialogue)
        if args.command == "verify-dialogue-spatial":
            from said.review.dialogue_spatial import verify

            return verify(args.original_dialogue, args.replacement_dialogue,
                          original_sha256=args.original_dialogue_sha256,
                          replacement_sha256=args.replacement_dialogue_sha256,
                          start_sample=args.start_sample, max_distance=args.max_distance,
                          window_samples=args.window_samples, confirm_stereo_lr=args.confirm_stereo_lr)
        from said.review.store import ReviewStore
        store = ReviewStore(args.root, output=args.output)
        if args.command == "serve":
            from said.review.server import make_server
            with make_server(store, args.port) as server:
                print(json.dumps({"url": "http://127.0.0.1:" + str(server.server_port)}), flush=True)
                server.serve_forever()
            return {"ok": True}
        return store.state() if args.command == "state" else store.export()
    if args.group == "game":
        if args.command == "texture":
            from said.game.texture_layout import run

            return run(args)
        if args.command == "wwise":
            from said.game.wwise_overlay import run
            return run(args)
        if args.command == "dash2":
            from said.game.dash2 import run
            return run(args)
        if args.command == "iostore":
            from said.game.iostore_chunks import run
            return run(args)
        if args.command == "survey":
            from said.game import survey
            return survey.survey(args.root)
        if args.command == "adapters":
            from said.game import adapters
            return adapters.install(args.install) if args.install else adapters.listing()
        if args.command in {"assets", "text"}:
            from said.game import adapters
            auto = False if args.no_auto_install else None
            if args.command == "text":
                return adapters.write_text(args.root, args.asset, args.out, auto_install=auto)
            return adapters.assets(args.root, kinds=args.kind or ("text", "audio"), auto_install=auto)
        if args.command == "evidence":
            from said.game import evidence
            return evidence.collect(args.root, providers=args.provider or None, max_cost=args.max_cost,
                                    auto_install=False if args.no_auto_install else None)
        if args.command == "lines":
            from said.game import lines
            document = lines.index(args.root, max_cost=args.max_cost, auto_install=False if args.no_auto_install else None)
            document = lines.public(document)
            rows = document.pop("lines")
            if not args.summary:
                document["page"] = lines.page({"lines": rows}, scene=args.scene, speaker=args.speaker,
                                              voiced=None if args.voiced is None else args.voiced == "yes",
                                              category=args.category, after=args.after, limit=args.limit)
            return document
        if args.command == "cast":
            from said.game import cast, lines
            document = lines.index(args.root, max_cost=args.max_cost, auto_install=False if args.no_auto_install else None)
            models = cast.scan_models(args.models)
            return {**cast.propose(document["speakers"], models, language=args.language),
                    "model_roots": list(args.models)}
        if args.command == "plan":
            from said.game import cast, lines, plan
            document = lines.index(args.root, max_cost=args.max_cost, auto_install=False if args.no_auto_install else None)
            proposal = None
            if args.models:
                proposal = cast.propose(document["speakers"], cast.scan_models(args.models), language=args.target)
            story = None
            if args.outline is not None:
                from said.game import outline
                story = outline.match(document, _json(args.outline))
            result = plan.build(document, target=args.target, mode=args.mode, cast=proposal,
                                include_interface=args.include_interface, story=story)
            rows = result.pop("items")
            if not args.summary:
                result["page"] = plan.page({"items": rows}, chapter=args.chapter, action=args.action,
                                           after=args.after, limit=args.limit)
            return result
        if args.command == "package":
            from said.game import cast, lines, package, plan
            auto = False if args.no_auto_install else None
            document = lines.index(args.root, max_cost=args.max_cost, auto_install=auto)
            proposal = None
            if args.models:
                proposal = cast.propose(document["speakers"], cast.scan_models(args.models), language=args.target)
            story = None
            if args.outline is not None:
                from said.game import outline
                story = outline.match(document, _json(args.outline))
            result = plan.build(document, target=args.target, mode=args.mode, cast=proposal,
                                include_interface=args.include_interface, story=story)
            if args.translations is not None:
                from said.game import translate
                result = translate.apply(result, _json(args.translations))
            return package.export(args.root, document, result, args.out, chapter=args.chapter, auto_install=auto)
        if args.command == "translation":
            from said.game import cast, lines, plan, translate
            document = lines.index(args.root, max_cost=args.max_cost, auto_install=False if args.no_auto_install else None)
            proposal = None
            if args.models:
                proposal = cast.propose(document["speakers"], cast.scan_models(args.models), language=args.target)
            result = plan.build(document, target=args.target, mode=args.mode, cast=proposal,
                                include_interface=args.include_interface)
            if args.action == "check":
                return translate.check(result, _json(args.sheet), require_all=args.require_all)
            from said.game import profile_draft
            target = profile_draft.check_target(args.root, args.out)
            if not target.parent.is_dir():
                raise ValueError("Parent of the output file does not exist")
            document = translate.sheet(result, chapter=args.chapter, context=args.context)
            with open(target, "xb") as handle:
                handle.write((json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            return {**document["totals"], "out": str(args.out)}
        if args.command == "timeline":
            from said.game import lines, timeline
            transcript = _json(args.transcript)
            document = lines.index(args.root, max_cost=args.max_cost, auto_install=False if args.no_auto_install else None)
            result = timeline.align(document, transcript, language=args.language, min_score=args.min_score)
            if args.summary:
                del result["lines"]
            return result
        if args.command == "outline":
            from said.game import lines, outline
            chapters = _json(args.outline)
            document = lines.index(args.root, max_cost=args.max_cost, auto_install=False if args.no_auto_install else None)
            result = outline.match(document, chapters, language=args.language, min_score=args.min_score)
            return outline.summarise(result) if args.summary else result
        if args.command == "library":
            from said.core.packs import PackStore
            from said.game import library
            return library.overview(args.root, limit=args.limit, seconds_per_game=args.seconds_per_game,
                                    auto_install=False if args.no_auto_install else None,
                                    follow_links=args.follow_links, applications=args.application,
                                    game_folders=args.game_folder, signatures=PackStore().game_signatures())
        if args.command == "mod":
            from said.game import mod
            if args.adapt_wav and args.unreal_base is None and args.godot_base is None:
                raise ValueError("--adapt-wav requires --unreal-base or --godot-base")
            if args.unreal_base is not None:
                if args.unity_map is not None or args.godot_base is not None or args.allow_extension_change:
                    raise ValueError("Choose only one packaging format")
                from said.game.unreal_overlay import build_overlay
                return build_overlay(args.package, args.unreal_base, args.out, adapt_wav=args.adapt_wav)
            if args.unity_map is not None:
                if args.godot_base is not None or args.allow_extension_change:
                    raise ValueError("Choose only one packaging format")
                from said.game.unity_bundle import build_bundle
                return build_bundle(args.package, args.unity_map, args.out)
            if args.godot_base is not None:
                if args.allow_extension_change:
                    raise ValueError("Godot overlays preserve resource names")
                from said.game.godot_overlay import build_overlay
                return build_overlay(args.package, args.godot_base, args.out, adapt_wav=args.adapt_wav)
            return mod.build_archive(args.package, args.out, allow_extension_change=args.allow_extension_change)
        from said.game import profiles
        if args.action == "draft":
            from said.game import profile_draft
            if args.out:
                profile_draft.check_target(args.root, args.out)
            document = profile_draft.draft(args.root, title=args.title, auto_install=False if args.no_auto_install else None)
            return profile_draft.write(args.root, document, args.out) if args.out else document
        if args.action == "validate":
            document = _json(args.file)
            return profiles.validate_draft(document) if isinstance(document, dict) and document.get("profile_kind") == "draft"                 else profiles.validate(document)
        return profiles.schema() if args.action == "schema" else profiles.load(args.name)
    if args.group == "ui":
        if args.command == "serve":
            return _serve_ui(args, model_provider=_drama_model_provider(args, serving=True))
        from said.ui.commands import status

        return status()
    if args.group == "inbox":
        from said.ui.commands import cli_inbox
        return cli_inbox(args)
    if args.group == "packs":
        from said.core.packs import PackStore
        if args.command == "import-private":
            return PackStore(private=True, source=args.private_source,
                             pin=getattr(args, "sha256", None)).import_private(args.id)
        if args.command == "open-private-take":
            return PackStore(private=True).open_private_take(args.id, args.source_root)
        store = PackStore(source=getattr(args, "source", None), pin=getattr(args, "sha256", None),
                          public_key=getattr(args, "public_key", None),
                          keep_snapshots=getattr(args, "keep_snapshots", False))
        if args.command == "find":
            return store.find(args.query, args.kind)
        if args.command == "install":
            return store.install(args.ids, args.kind)
        if args.command == "remove":
            return store.remove(args.id)
        return getattr(store, args.command)()
    if args.group == "dialogue":
        from said.dialogue import cli as dialogue_cli
        return dialogue_cli.run(args)
    if args.group == "project":
        from said.project import cli as project_cli
        return project_cli.run(args)
    if args.group == "agent":
        from said.agent import contract, language
        if args.command == "check":
            return contract.check(args.root)
        if args.command == "mirror":
            return contract.mirror(args.root)
        if args.command == "operations":
            if args.command_name is not None:
                return contract.operation(args.command_name)
            if args.workflow:
                return contract.load()["workflows"][args.workflow]
            return contract.load()
        if args.command == "languages":
            return language.languages()
        return language.lint(args.root)
    return {"schema": "said.environment.v1", "ok": sys.version_info >= (3, 12),
            "python": platform.python_version(), "platform": sys.platform,
            "version": __version__, "runtime_dependencies": []}


class _SafeParser(argparse.ArgumentParser):
    def error(self, message):
        from .core.diagnostics import public_error
        super().error(public_error(message))


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.group == "mcp":
        from said.agent import mcp_server

        from said.core import capabilities
        try:
            registry = capabilities.configured(args, args.root)
        except (ValueError, OSError, TypeError, RecursionError):
            print("Invalid capability configuration", file=sys.stderr)
            return 1
        return mcp_server.serve_stdio(args.root, registry=registry) if registry else mcp_server.serve_stdio(args.root)
    # Keep redirected JSON portable on Windows, where pipes can use the local code page.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None and not sys.stdout.isatty():
        reconfigure(encoding="utf-8")
    try:
        result = dispatch(args)
        if result is None and args.group == "inbox" and args.command == "mcp":
            return 0
        compact = (args.group == "packs"
                   or (args.group == "dialogue" and args.command == "query")
                   or (args.group == "text" and args.command == "brief" and not args.full)
                   or (args.group == "agent" and args.command == "operations"))
        formatting = {"separators": (",", ":")} if compact else {"indent": 2}
        if isinstance(result, dict) and result.get("ok") is False:
            from .core.diagnostics import public_error
            result = public_error(result)
        print(json.dumps(result, ensure_ascii=args.group in ("packs", "project"), **formatting))
        return 1 if isinstance(result, dict) and (result.get("ok") is False or result.get("rejected")) else 0
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        from .core.diagnostics import public_error
        error = public_error({"kind": getattr(exc, "kind", "input"), "message": str(exc)})
        print(json.dumps({"ok": False, "error": error},
                         ensure_ascii=args.group in ("packs", "project")))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
