# Dialogue maps

A dialogue map carries the facts needed to recover local text and reuse timing and speaker attribution. The public map contains content fingerprints, asset locators and reviewed metadata. The CLI writes recovered text to a private per-user SQLite database.

## Commands

| Command | Input and output |
| --- | --- |
| `dialogue extract` | Read the installation under `--root`, compare each locator with its fingerprint, and save successful references to the local cache. With no locale filter, inspect all mapped installed languages. |
| `dialogue verify` | Check the cache by default. Supply `--root` or `--private-pack` to read the sources again. `--audio-root` additionally checks the SHA-256 of every selected audio file. |
| `dialogue transcribe` | Use `--audio-root` and `--model` for CPU faster-whisper through an installed GameDub runtime. Candidates are cached by file digest, trim and canonical speaker. |
| `dialogue show` | Read one stable `--line` ID. Add `--text` explicitly to display locally cached text. |
| `dialogue who` | Resolve speakers and addressees by `--line` or `--scene`. Use `--locale` for the display label. |
| `dialogue query` | Read a paginated projection for `translate`, `timing`, `speaker_audit` or `cast`. Choose `--scene`, `--locale`, `--limit` and `--max-tokens` as needed. |
| `dialogue binding` | Return the identity and shard-index digest used by the take manifest. Add `--takes-header` and `--takes` to verify its exact line and occurrence pairs. |

```sh
said dialogue extract --map dialogue/map.json --root installation
said dialogue verify --map dialogue/map.json --locale en
said dialogue transcribe --map dialogue/map.json --audio-root installation --model model-snapshot
said dialogue show --map dialogue/map.json --line line-0001
said dialogue who --map dialogue/map.json --scene intro --locale de
said dialogue query --map dialogue/map.json --view timing --scene intro --limit 5
said dialogue binding --map dialogue/map.json
```

The cache defaults to `%LOCALAPPDATA%/said/dialogue/text-v1.sqlite3` on Windows, `~/Library/Application Support/said/dialogue/text-v1.sqlite3` on macOS, and `$XDG_DATA_HOME/said/dialogue/text-v1.sqlite3` or `~/.local/share/said/dialogue/text-v1.sqlite3` on Linux. Pass `--cache` to select another private database. Successful references from a partial extraction are available immediately. A source change exits with status 1 and leaves the previous verified cache entry available for its original fingerprint. A new map using the same locator with a different expected fingerprint reports `version_mismatch` until the new source verifies. For an explicit locale, a missing source is an error. When discovering locales, the presence of any mapped table for a locale makes missing tables of its source type errors. Result counts identify skipped languages and unavailable or withheld text.

Pass `--progress-workspace` with an existing local workspace to publish
the text-reference verification stage to its `pipeline/status.json`. Place
this workspace outside any supplied `--root` and `--audio-root`. The report
counts checked references, including failed checks and optional sources that were
skipped. A finished count and a successful verification are shown separately.
The optional audio checksum pass starts after text verification has published
its terminal state and released the workspace lock. A new invocation starts a
new measurement series.

## Identity and releases

- `work` is the language-neutral namespace. Mint a line ID once per authored dialogue unit from a persistent editorial or engine event anchor. The SDK helper `line_id(work, anchor)` hashes the work and anchor. The profile author carries the ID forward even if source keys, cue ordinals or timing change. Freeze the anchor-to-ID assignment at first publication. An unreviewed content or timing match cannot establish identity. Reuse an ID across editions only when the authored line is the same. A repeated line can have multiple occurrence IDs.
- The public record applies to one `build` and is revised with an integer `revision`. `inherits` pins the reusable `said.game.profile.v1` or `said.media.format.v1` ID and version. The profile catalog checks this binding. The CLI verifies the user installation per asset and accepts an unchanged asset across builds with the same fingerprint. It does not choose a different build automatically.
- The Bible remains the owner of character, voice cast and localization-line identity. The map stores these IDs. Occurrences may select a subtitle track reference or a locale-specific audio take without changing their line ID. Branch, mission, episode and trigger are independent occurrence IDs or attributes. Barks and cutscenes use distinct enums.
- Small maps may keep inline `lines` or the original fixed-prefix `shards`. Large maps use the `packs` index and compact JSONL from `transport.partition_packs`, with Zstandard compression by default. Each part binds its row count, byte SHA-256 and map revision, and is limited to 2,000 rows and 1,000,000 uncompressed bytes. Logical units group core records and each locale has its own part. A line with occurrences in several units is stored once. The core indexes every unit from which it can be found.
- A film or series chooses one `reference_cut_id`. Each alternate cut is a verified `editions/<cut>.delta.jsonl` overlay and is selected with `--cut`. Changes can remove, add or reposition an occurrence, add a new line, or replace its locale records. The overlay addresses existing records by their original IDs. New lines and occurrences require their own IDs. Cut placement, subtitle windows and measured speech remain distinct.

## Pack selection and projections

Install a map's metadata using its `dialogue:<work>:<build>` ID. Search the catalog for `dialogue-shard` IDs and install the relevant core or locale part. Each locale part depends on its core part and the map automatically. Missing part errors state the exact pack ID to install. An offline query can select a scene and locale without opening unrelated core parts or other language parts. Install all required parts for a whole-map operation. A cut overlay can affect any unit, so resolving an alternate cut needs the full base map.

```sh
said packs find demo --kind dialogue-shard
said packs install dialogue:demo:release --source ./catalog
said dialogue query --pack dialogue:demo:release --scene intro --locale de --view timing
```

JSONL data uses compact fields such as `occ`, `spk`, `aud`, `txt` and `sp`. Query output projects readable keys and emits a revision-, cut- and filter-bound `next_cursor`. Use it with `--cursor` to resume. The budget counts UTF-8 bytes as a conservative token bound. Translate output includes no text by default. Supply `--text` to request local cache entries with their authority or ASR status, and `--with-sources` on the speaker audit for detailed evidence IDs.

### Chapter and mission selection

An importer can record `chapters` on each occurrence using stable chapter IDs
from the mapped edition. An occurrence can belong to several chapters. Use
an explicit empty list for an occurrence available independently of chapters.
Omit the field when chapter membership is unknown. A single bank, clip or line
can appear in more than one place. Record the chapter of each use.

```sh
said dialogue query --map dialogue/map.json --locale de --view assets --chapter chapter-1
said dialogue query --map dialogue/map.json --locale de --view assets --chapter-independent
```

The asset view returns the occurrence identity and the locale's audio reference
IDs, path pattern IDs, locator keys and digests, including clip ranges when
available. Use `--mission` or `--episode` to narrow the selection further.
Chapter filtering includes only exact membership; the separate
chapter-independent query returns only explicit empty lists. Missing chapter
metadata stays visible in an unfiltered asset query. These queries are read-only
and return the current map and cut binding for use when planning a render batch.

```sh
said dialogue query --map dialogue/map.json --view coverage --progress-workspace project
```

Coverage counts each occurrence once, including explicitly chapter-independent
occurrences among classified uses. Per-chapter counts may overlap. The optional
workspace receipt displays the measured share of classified occurrences in the
local interface. It describes the indexed map and cut. Source discovery and
render completion have their own counters.

Use Python 3.14+ for standard-library Zstandard support, or install the `zstd` extra with the standalone package on Python 3.12 or 3.13. Uncompressed JSONL remains suitable for offline development fixtures. [Python Zstandard documentation](https://docs.python.org/3.14/library/compression.zstd.html)

## Take manifest binding

The `said.take.manifest.v1` header uses the map's `title_id` (or its `work` if no title is specified) and the exact `build`. Its `dialogue_map` object comes from `dialogue binding` and contains the map's ID and SHA-256 over its canonical manifest, including the selected cut when applicable. Packed manifests already pin every part digest. Read `line_id` and `occ` directly from `dialogue query --view timing`. Copy the pair verbatim into each take row. The validator rejects duplicate pairs, cross-line occurrences, revision changes and cut mismatches. It does not interpret audio fit or decide which take to use.

```sh
said dialogue binding --map dialogue/map.json --takes-header batch.manifest.json --takes batch.takes.jsonl
```


## Time, source locators and language matrix

Each audio reference pins an installation-relative path pattern, key, file SHA-256 and file duration. `clip` is a file-relative interval. `speech` is a measured interval relative to the clip start or the full file start. An unresolved clip is recorded as `timing_state: review` and supplies no ASR window. The occurrence's `engine` interval has its own clock and provenance kind. Subtitle presentation windows belong to the occurrence, locale and text reference. A text reference can independently pin its source cue window. All intervals are half-open integer milliseconds. Subtitle alignment and engine deadlines need distinct evidence.

A text reference holds a table ID, key and optional namespace, SHA-256, character count, whitespace-token count and optional duration. The `nfc-space-v1` normalization uses Unicode NFC, joins runs of Unicode whitespace with one space, trims outer whitespace and hashes the UTF-8 bytes. Case, punctuation and wording remain significant. Counts use Unicode code points and whitespace tokens. Subtitle parsers remove presentation markup before normalization. Text durations are verified for timed subtitles, while untimed tables provide no independent duration measurement.

- LOCRES v0-v2 uses the existing reader. Key mode `sha256` retains the length-prefixed namespace/key digest from the first implementation. Native opaque IDs use `opaque_id`. Keys longer than 64 characters, whitespace and sentence punctuation are rejected. Text-keyed engines must declare `hashed_key` and publish `kh = SHA-256(raw native key UTF-8)`. The reader provides raw keys in memory and SAID hashes them before lookup. Duplicate locators fail.
- SRT, ASS and WebVTT share the existing GameDub parsers. Keys are one-based cue ordinals in file order. A table can select an absolute embedded stream in a local MKV, WebM, MOV or MP4 using FFmpeg stream copy. The codec must match the declared format. The same readers handle UTF-8 sidecars. Other native readers can be registered as trusted plugins. The CLI enables them by explicit recipe ID. [Reader contract](dialogue-reader-plugin.md)
- The locale matrix distinguishes `available`, `absent`, `unknown` and `withheld`. An omitted locale is unknown. ASR requires explicit absence across the complete declared matrix, an unambiguous canonical speaker and a measured speech window in a verified local asset. Missing assets or version mismatches do not make a line ASR-eligible. An optional locale-level `asr` record with `hash_src: "asr_verified"` and `norm_sha256` pins a previously checked transcript without publishing it. A match is labeled `asr_verified`. A difference reports `asr_drift` and keeps the local candidate separate from reference text.
- The optional `said.dialogue.text-pack.private.v1` format uses work, locale, table, namespace, key and local text. It is read only when requested with `--private-pack`. It can populate declared private transcript or adaptation tables after fingerprint verification. Its contents cannot serve as official-installation text. Keep the pack and database outside the public catalog.

## Speaker resolution

Allocate an unnamed ID as `unnamed:<scene>:<descriptor>:<ordinal>` from the closed role vocabulary. Assign ordinals once in editorial order and carry them forward. Localized labels use vocabulary terms and ordinals, with English fallback when a locale's labels are unavailable. A locale-specific voice cast ID can link an otherwise unnamed role to a credited additional voice.

Use picture, dialogue context, original-language politeness form and then voice similarity to evaluate attribution. Archive material excludes voice-similarity evidence. Preserve evidence IDs and confidence from the original review. Episode analysis can supply candidate groupings and accepted visual corrections through GameDub's existing Sight stage. A transient cluster number is never a role ID.

Correct a single occurrence by editing its attribution. Correct an entire grouping or merge scene-local roles by setting `merge_into` on the source role. References retain the original ID. Lookup follows the canonical target in speaker and addressee fields. Keep an evidence reference for each merge. The validator rejects cycles and foreign scene scopes. Reassigning identity or boundary facts invalidates the corresponding ASR candidate binding.

## Public catalog validation

Public map and shard schemas have closed fields at all levels. The catalog adds its existing external private-pattern and scoped allow checks to every file, including the shard paths. The optional private text pack is excluded from all public record types. Field closure cannot identify dialogue substituted for a valid-looking opaque ID, so authoring also distinguishes source-provided IDs from text and hashes opaque LOCRES keys when appropriate.

The version-one scope is the mapped assets and declared variants. Engine-specific source discovery, encrypted or unsupported formats, automatic edition reconciliation, visual review of new speaker assignments and localized display vocabularies beyond the shipped translations require separate evidence or adapters.
