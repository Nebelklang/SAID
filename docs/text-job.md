# Text jobs

For a first run, follow the [one-line example](../README.md#quickstart-for-a-local-assistant).
Work in an empty private folder. Use a copy of the input with its original
encoding. Submit each command separately and stop on failure.

| Task | Required evidence before continuing |
| --- | --- |
| Make a job | The output identifies the intended job. The source is fresh. The entry count matches the input. |
| Read a brief | The source and destination languages match the request. The row IDs and tokens match the source. |
| Choose wording | Resolve open questions for the right occurrences. Confirm the wording and any required context with the reviewer. |
| Accept | Inspect the returned IDs and texts. Stop if anything was rejected. |
| Deliver | Require zero missing entries and a successful check of each accepted row. Export to a new file and verify the resulting values. |

Use `said text status --job project` to see what remains. A brief may be
shorter than the job. `said text check --job project` validates the accepted
subset. An empty subset can pass. For a complete delivery, run

```sh
said text check --job project --require-complete
```

Look for `ok` and `source_fresh` set to true, a positive `coverage.total`,
`coverage.missing` equal to zero and the intended IDs in `checks`.
An intentional partial export can keep untranslated source strings.
Label such an output as a draft and identify the remaining entries.

## Starting with a source in the browser

Use a fresh destination for this alternative setup. Bind one project and source when starting the local UI to confirm creation in the browser.

```sh
said ui serve --create-project project source.json json en-US en-GB
```

Check the source, destination, format and language codes in Workspaces and select
**Create project**. SAID pins the source SHA-256 at launch and checks it before
creating the project. Relaunch with the same arguments to reopen that project.

| Input | Shape |
| --- | --- |
| Source JSON | ID-to-text object or list of `{id, text}` |
| Translations | ID-to-text object, original tokens or briefing sentinels |
| Scope | project, term, entry (requires IDs) |
| Export gate | fresh source, all questions answered, current decisions and token checks pass |

Use the `said-text` skill for answers. Existing paths are protected. An unchanged LOCRES export preserves source bytes.

Run `said text check --job project --require-complete` first. Only after an
explicit export request, replace CHECK_ID with the returned `check_id`.

`said text export --job project --output localized.json --require-complete --check-id CHECK_ID`

The ID binds the job location, settings, accepted translations, decisions,
Bible state and German address preferences. A moved project needs a fresh
check. The ID is a precondition, not a signature. Older clients can still
export without it. Stop on failure and inspect `next_action` when present.

Use `--require-current-context` to require an accepted context receipt for every
accepted translation. The export checks those receipts under the project lock
before creating the output. Use `said bible review --job project` to find
affected or uncertain lookups. Refresh the lookup and accept with
`--context-receipt` again, even if the wording stays the same. Untranslated
source entries pass through unchanged. This check covers the accepted lookup, wording, and the historical Bible snapshot
used for acceptance. Reaccept the same wording with a fresh context receipt if
the stored receipt predates the wording or Bible snapshot hash. Register and
language-switch usage still need editorial review.

| Briefing field | Meaning |
| --- | --- |
| `entries`, `questions` | Ready units and ambiguous source groups |
| `bible` | Shared work, revision and resolver |
| `evidence` | Referenced material and provenance, once per record |
| `later_knowledge`, `uncertain`, `conflicts` | Background, unresolved scope and contradictions |

Use `--question-limit` and `--question-offset` to page questions independently of `--limit`. Use `--full` for the diagnostic view. [Legacy jobs](migration.md).

## Subtitle conform

Use the optional subtitle-conform dependency group for manifest validation.
The conform commands accept individual cue payloads with original control
bytes and line endings. A document reader or game adapter supplies these
payloads and measured display durations. The source and cache inputs stay local.

    said text subtitle-limits --catalogue catalogue.private.jsonl
    said text conform --take-manifest scene.manifest.json --cache cache.private.jsonl --limits limits.json --output new-bundle
    said text verify-conform --take-manifest scene.manifest.json --cache cache.private.jsonl --limits limits.json --output new-bundle

Store the first command's JSON result as the limits input. The output directory
must be new. A usable bundle contains both files, and verification checks both
against the inputs again. The plan carries only digests, decision codes and
counts. The UTF-8 private overlay carries replacement text and its input and
output byte hashes. A format adapter uses the named cue address and the
declared payload encoding to recover the exact proposed bytes.

Both JSONL inputs are UTF-8 with LF-terminated records. Their first records
declare title_id, build_id, target_locale, and format (rage, srt, ass or
webvtt). The private catalogue declares schema said.subtitle.catalogue.private.v1
and supplies text and optional display_ms per record. Measure width from the
official target-locale cue population and reading speed from the subset with
independent display times. The policy uses observed maxima. Record the sample
coverage alongside the limits. Audio duration has its own clock.

The cache declares schema said.subtitle.conform.cache.private.v1, the exact
dialogue_map object from the take manifest, and manifest_sha256 over its header
bytes. One private record per line_id and occ carries source and optional
wording objects. Source holds address, encoding, text, sha256 over the encoded
payload, and optional display_ms. The address is an ordered list of adapter
address components. Use the same address for all occurrences of a shared
physical row, including those keeping stock. Rewrites need address coverage for
every manifest occurrence because one missing address can share an existing
target. When coverage is incomplete, otherwise rewritable cues stay in review
with `source_aliases_unverified`. Known conflicts retain
`shared_source_conflict`. Wording holds text, its UTF-8 sha256, and
take_pcm_sha256 copied from the verified wording gate receipt.
Bind the source from raw recovery before any normalization and the wording
from the gate for that exact accepted take.

The RAGE adapter exposes capture in said.game.rage_subtitles. It takes the
existing CaptionRows reader, the asset ID and the canonical namespace and key
from the dialogue map. It hashes the exact pool string before any cleaning.

Equivalent wording keeps the original bytes. A review reason records missing
evidence, an ambiguous boundary, a conflict at a shared address, or a failed
layout or reading gate. Every whitespace run is preserved byte for byte.
A wording change that requires adding or removing a separator needs review.
Control tokens are immutable in version one. RAGE marker values
and position between anchored text runs are preserved, and all other
occurrences of a rewritten shared address must agree.

The standalone overlay is an adapter handoff. Applying it to a native game
table requires a writer, independent native readback, verification of all shared
references, and runtime acceptance for the exact build.

### Verified cue sources

Conform can verify cue addresses and timing against a selected dialogue map and
installed source. Set `--cue-map` and `--cue-root` together. Use `--cue-cut`
for a selected cut and `--cue-locale` for a caption locale different from the
take manifest's target locale. Use `--cue-clock` to select a labeled display
clock. Omitting it selects placements without a clock label.

    said text conform --take-manifest scene.manifest.json --cache cache.private.jsonl --limits limits.json --output guarded --cue-map dialogue.json --cue-root installation --cue-clock display --reader-plugin caption-reader
    said text verify-conform --take-manifest scene.manifest.json --cache cache.private.jsonl --limits limits.json --output guarded --cue-map dialogue.json --cue-root installation --cue-clock display --reader-plugin caption-reader

A guarded invocation selects exactly one subtitle placement for each cache
occurrence in the selected locale and clock. The text reference supplies the
table and locator. The placement supplies the display duration. A guarded plan
includes a cue binding digest and requires equivalent evidence during
verification. Existing calls without a cue map keep the current cache contract.

RAGE uses a trusted raw caption reader with the map's namespace and key. Its
guarded address uses the installation-relative resolved asset path, namespace
and key. Guarded SRT accepts UTF-8 sidecars with LF or CRLF cue boundaries.
The address uses the resolved installation-relative sidecar path and one-based
ordinal in file order. The printed cue number is separate. The sidecar reader
verifies the cleaned text and the declared source window and preserves the raw
payload for Conform. The occurrence placement supplies the display duration.
Embedded SRT stays outside guarded sidecar verification. Native writing and
complete physical alias coverage remain adapter responsibilities.

## Consumed context

To bind a register, pronunciation or address choice to acceptance, pass an optional
receipt file alongside the text. The JSON object maps each unit ID to one receipt
object from `said.core.context_dependency.bind` or to a nonempty array of receipt
objects that were used together for that same wording. Each array member must have
a distinct pair of check kind and subject. Array order does not affect acceptance.

Resolve units with
`said.core.bible.resolve_units` or read their full Bible packets in a briefing.
Bind the effective value used, the rule or fallback ID and immutable revision,
and the policy pin. For a fallback, the packet must establish a specific miss.

```sh
said text accept --job project --file translations.json --by editor --context-receipt consumed.json
said bible review --job project
```

Acceptance checks every supplied lookup and stores them as one context version.
Reapproval with the same text can append a new version while retaining history.
The latest supplied version defines the active set. Resupply all applied receipts
when renewing that set. A changed translation needs its own context acceptance. Review
reports `basis: consumed_context` and compares applicable Bible changes to that
consumption. This comparison checks evidence and can require re-resolution.
Audio regeneration and release depend on the verified effective result and the
production contract. Raw register changes enter this path once represented as
scoped Bible decisions. External fallback revisions and policy changes require
a new receipt from the consuming workflow.
