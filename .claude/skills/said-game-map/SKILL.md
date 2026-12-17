---
name: said-game-map
description: Survey an unknown game folder, map assets or port an existing mod.
---

In your answer replace GAME with the supplied folder, even when it is relative. Never emit a placeholder if a folder is given. Quote paths containing spaces. In PowerShell set $env:SAID_NO_AUTO_INSTALL='1' before the command. In a POSIX shell use export SAID_NO_AUTO_INSTALL=1.

For a census only, run survey and stop. It never installs adapters. If installation is forbidden, set SAID_NO_AUTO_INSTALL=1 in the process environment before any game command. Do not append --no-auto-install to survey.

For porting an existing mod, go directly to the porting section. For a recorded scene use said-media. For a new mapping, keep build, language and platform evidence together. A successful package still needs a target test.

## When to use

A game folder has no SAID profile yet. The game may be fully voiced, partly voiced or unvoiced. Use this
skill to learn what the folder contains and to prepare a dub package. For protected text jobs use `said-text`.

## Ground rules

- The game folder is read-only. Never write into it and never launch the game.
- Everything found is a candidate derived from files until a person confirms it. Never invent a mapping.
- Write only into a work folder outside the game. Replace `GAME`, `WORK` and `MODELS` below with real paths.
- Adapters install themselves when needed. Set `SAID_NO_AUTO_INSTALL=1` to stop that
  and report the missing adapter to the person instead.

## Recover existing voices from an older edition

Use the local WebUI to select the destination game folder. Open **Restore existing
dubbing**, select the extracted earlier edition and choose the intended source
and destination language folders if prompted. This needs no speech model. Review
each match by listening and by checking the scene and text; a path match alone
does not establish that the wording or performance is correct.

The output has an Overlay, Review and edition.json. Review records stay
open for editing or fitting. Unmatched lines may enter the normal translation
and dubbing workflow. Extracted speech WAVs and supported legacy Telltale VOX
up to 4 MB per take enter this comparison. A numeric resource ID is a candidate;
check both voices and available reference wording.

For Telltale, choose the original and destination animation languages when
offered. Native animation candidates go to Review. The audio-derived mouth
curve is separate from the native animation. Use Build archive copies only
after reviewing the member mappings and available disk space. Confirm the
new archive and animation in the target game. See docs/telltale-formats.md
for the exact tested layouts and dependencies.

## Several games?

Start with the library overview (read-only, one row per sub-folder). `verdict`: `text_and_voice` means a dub is feasible, then `text_only`, `voice_only`, `unclassified_audio` (sound files that nothing marks as speech), `nothing_found`, `unread_formats` (see `unread`), `reader_missing` (an optional reader is not installed; `said game adapters` names the install command), `failed` (`error`). Sub-folders that are links appear under `skipped` with reason `link`; add `--follow-links` to scan them (links inside a game are never followed); a link whose target is gone is `unavailable`.

Every row has a `kind`: `application` (a runtime, tool or redistributable; `kind_reason` names the rule) or `game`. Totals count games only. Force a kind with `--application NAME` or `--game-folder NAME` (case-insensitive, repeatable).

```sh
said game library LIBRARY --seconds-per-game 60
```

## The ladder

Run the steps in order and stop when the answer is clear. Each step prints JSON.

1. Survey: a read-only census of the folder (what the folder holds).

```sh
said game survey --root GAME
```

2. Assets: list text and audio assets of supported containers. Add `--kind text` or `--kind audio` to narrow.
   To read one text asset, write it as UTF-8 into the work folder.

```sh
said game assets --root GAME --kind audio
said game text --root GAME --asset ASSET-ID --out WORK/asset.txt
```

For a local texture use the texture extra and the verified PP-OCRv6 small_det and medium_rec directory. Only use a trusted on-device vision server without forwarding. The assistant project must contain the image. Use a font supporting the target script (default Arial on Windows).

```sh
said game texture --image GAME/sign.png --models MODELS --language de --assistant WORK/assistant.json --provider vision --output WORK/new-layers
```

Without a provider pair, supply `--translations WORK/lines.json` (source strings mapped to translated strings) or omit it for OCR analysis. Inspect layout.json. A review blocks all layers. For a preview composite repair.png then text.png over the unchanged source at native resolution. Keep the original and request visual approval. OCR readback cannot certify typography or background quality.

Add `--svg` to a preview request for a self-contained local preview.svg. It contains the decoded source and repair as embedded PNG layers. Each translated line has a separate group of paths matching the native pixel grid, including its antialiasing. Recolor or move the group in an SVG editor. For new wording, edit the translations JSON and render into a fresh output directory. The SVG contains the artwork and should stay private.

Use `--layout FILE` for a private JSON correction tied to the original file by `source_sha256`. Include `lines`, `protect` and `decoration`. Coordinates run from 0 to 1000 on each axis. Order quad corners clockwise from top left. Account for every OCR ID once with a string target or null to keep it. To split a merged reading, keep its ID with a null target and add rows with null ID, source, quad, target and the original ID in `replaces`. The output records the layout file hash. Review any missing translation or uncertain reading before retrying.

Only a local layout can request `contrast` (red-blue, green-blue or red-green) for small lettering brighter in the first channel. Both scales must agree on the source and translation. Alternatively supply `pixel_glyphs` for missing characters in a regular, opaque two-colour pixel strip. Map each missing character to equal-width rows using # for ink and . for background. Keep the strip axis-aligned at native resolution and reuse its existing letters. Keep private glyphs out of shared profiles.

3. Evidence: cheap claims that tie audio files to lines and scenes (file names first, heavy providers last).
   Lower `--max-cost` to skip expensive providers.

```sh
said game evidence --root GAME --max-cost 2
```

4. Lines: the index of dialogue lines with scene, speaker and audio. Start with the summary, then page.
   `languages` lists the text languages found, `category` is `dialogue`, `interface` (menus and system text) or
   `direction` (stage directions, never spoken), `voiced` tells whether a line has audio. Filter with `--scene`, `--speaker`, `--voiced yes|no` and
   `--category`; page with `--limit` and `--after LINE-ID`.

```sh
said game lines --root GAME --summary
said game lines --root GAME --voiced no --category dialogue --limit 50
```

5. Cast: propose local voice models per speaker from names only. Model files are never opened.

```sh
said game cast GAME --models MODELS --language de
```

6. Plan: decide per line what the dub needs. `--mode` is `auto`, `replace` (redo every line), `complete`
   (only lines without target audio) or `new`. `action` is `keep` (target audio exists) or `produce`.
   `method` is `voice_to_voice` when source audio exists and `text_to_speech` when only text does.
   `needs_translation: true` means no text in the target language exists yet; get it first.
   `speech_source` is the plain text to speak. `delivery` is `existing_asset`, `sibling_asset` or `new_asset`.

```sh
said game plan GAME --target de --mode auto --models MODELS --summary
said game plan GAME --target de --chapter SCENE --action produce --limit 100
```

7. Translate: when `needs_translation` is true, SAID writes a sheet of those lines with neighbouring lines as
   context. A person or a tool outside SAID fills each `target`; SAID does not translate. The checker rejects an
   unknown or duplicate line, an unchanged target, empty ones with `--require-all`, markup tags and a changed placeholder set (`%s`,
   `{0}`), and it warns about large length or punctuation changes.

```sh
said game translation sheet GAME --target de --chapter SCENE --out WORK/sheet.json
said game translation check GAME --target de --sheet WORK/sheet.json
```

8. Package: export clips, texts and delivery targets of one chapter into a new folder outside the game.
   The folder must not exist yet. Add `--translations WORK/sheet.json` to apply a checked sheet. Each entry gets `deliver.kind`: `replace_member`, `add_member` or `unresolved`.

```sh
said game package GAME --target de --chapter SCENE --out WORK/package
```

9. Produce: the producer (a person or a voice tool outside SAID) fills `takes/LINE-ID.wav` for each entry of
   the package. SAID does not synthesize speech here.

10. Mod: build the archive from finished takes. SAID does not transcode audio and never installs anything into
   the game. A take whose extension differs from the game file is skipped unless `--allow-extension-change`
   is given, and it is then only renamed, not converted.

```sh
said game mod WORK/package --out WORK/dub.zip
```

11. Profile: keep what was learned as an unverified draft so the next run starts further along.

```sh
said game profile draft --root GAME --title "Game title" --out WORK/profile.json
said game profile validate --file WORK/profile.json
```

## Story chapters (optional)

Before spending effort on video transcripts (`timeline`), bind scenes to story chapters cheaply with `outline`.
You supply the outline as JSON (from a wiki chapter list, a walkthrough, or your own knowledge); SAID downloads nothing.

```sh
said game outline GAME --outline WORK/outline.json --summary
said game plan GAME --target de --outline WORK/outline.json --summary
```

Shape: `{"chapters": [{"title": "Kejim Outpost", "places": ["kejim"], "characters": ["Kyle"], "keywords": [], "quotes": [], "summary": ""}]}`
in story order; only `title` is required. With `plan --outline` the plan's chapters come in story order. The result lists scenes per chapter (`order` is a story order for a dubbing
plan), plus `ambiguous` and `unassigned` scenes with candidates. All of it is candidates: check wrong or ambiguous ones.

## Reading uncertainty

- `complete: false`: some container could not be read or an adapter is missing or skipped. Report what is
  missing. Do not treat counts as final; install the adapter (ask first when auto-install is off) or narrow the scope.
- `ambiguous: true`: evidence points to more than one line or scene. Ask the person which is right, or leave
  the line out of the package.
- `language: null`: the language of a clip or text is unknown. Ask the person; do not guess from the file name.
- `status: candidate`: nothing is confirmed. Present results as proposals and ask before relying on them.
- `voice_status`: `matched` means a model matched by name, `test_only` means only test-quality models matched,
  `none` means no model. Ask the person to choose a voice for `test_only` and `none`; do not substitute one.
- `deliver.kind: unresolved`: SAID cannot tell where the take belongs in the game (`reason` says why, for
  example a missing adapter or a new asset that needs an inject adapter). Leave those lines out of the mod
  and report them.

## MCP tools

The read-only steps above (library, survey, assets, evidence, lines, cast, plan, timeline, outline, adapters) are also
available as MCP tools named `game_<step>` through `said mcp serve`. Writing steps are not offered, and nothing
is installed. Pin the server to your game folders with `--root DIR`. Config for an MCP client:

`{"command": "said", "args": ["mcp", "serve"]}`

## WebUI alternative

For a person who prefers a browser, start the read-only game view with voice models and a work folder.

```sh
said ui serve --game GAME --voice-models MODELS --work-dir WORK
```

## Port an existing speech or effects mod

Use the writable local browser workspace. Open **Port a mod**. Read
`docs/game-profiles.md` before selecting files. Ask for the edited file, its
original bank when applicable, and one corresponding original per destination.
Use **Identify files** first. Report observed container and codec separately.
A matching extension, a console name or a model response is never proof.

- Keep every source untouched. Never choose music or a whole installation.
- Compare unmodified source to unmodified destination. Names and waveform
  scores are suggestions. For ambiguity let the operator listen and choose.
- Reject unsupported codecs, unknown tables, collisions or overlong takes.
  Never truncate, guess offsets, change the target clock or drop an edit.
- After an explicit review, check the per-platform result hashes and preserve
  `report.json` locally. Keep a reusable `port-profile.json` with that review.
  A passed structural check leaves listening and real-game tests open.
