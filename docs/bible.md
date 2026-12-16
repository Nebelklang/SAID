# Bible context

```sh
said bible import --job project --file examples/crossmedia/bible.json
said bible decide --job project --file decision.json --by editor
said bible decide --job project --file decision.json --by editor --verify-pack-source
said bible review --job project
said bible review --job project --include-context
said bible apply --job project --ids harbour/greeting --by editor
```

Use `--include-context` to rebrief affected occurrences, including accepted lines whose wording still passes text validation. A review unit with resolved current material includes a `context` packet when its status is `affected` or `possibly_affected`. The packet uses the review's Bible revision and retains any uncertain or conflicting material for the editor. Untouched units keep their normal status fields. Reviewing context leaves the existing text and acceptance history intact. Submit any renewed context receipt through text acceptance.

| Kind | Binding |
| --- | --- |
| `world_fact` | Continuity |
| `character_belief` | Holder |
| `utterance_claim` | Unit |
| `localization_decision` | Target locale and scope |

`said.bible.profile.v1` contains production, units and layers. `said.bible.snapshot.v1` accepts flat entries. See the [cross-media fixture](../examples/crossmedia/bible.json) and [alternate profiles](../examples/crossmedia/profiles.json).

| Layer | Role |
| --- | --- |
| Universe, franchise | Shared setting and names |
| Continuity, line | Canon and editorial membership |
| Work, edition, unit | Medium, cut and inventory binding |
| Localization line | Locale-specific editorial policy |

A reboot inherits franchise names and terms. Plot facts stay in their continuity. Scope can narrow by unit, character, term, locale, scene, branch or condition. Identity fields: character, actor, voice_cast, voice_edition, recording_channel.

| Spoiler policy | Ordering |
| --- | --- |
| `release_order` | Work release sequence/date |
| `in_universe_chronology` | Continuity chronology |
| `explicit_cutoff` | Declared known works |

Use `revealed_in` and `spoiler_aliases` for intentional ambiguity. Unknown order stays uncertain.

```json
{"id":"greeting","kind":"localization_decision","revision":1,"status":"confirmed","source":{"ref":"editorial-guide","revision":"1"},"scope":{"units":["harbour/greeting"]},"check":{"kind":"exact","value":"The beacon is ready."}}
```

Checks: exact, contains, address_form, pronunciation, register, note. Contains and address form accept `forms` and `case_sensitive`. Reapply requires one conflict-free exact choice per explicit unit. Revise by ID. Override fields: `target_id`, `target_revision`, `reason`.

Use a `register` decision to bind editorial guidance on period vocabulary, formality, regional usage or meaningful language switches. Give it a stable `subject` and scope it to the relevant scenes, roles or story conditions. A period scene and a future street scene can use different values for the same subject. The translation workflow records the directive it used through the context receipt. Evaluate naturalness and period fit during language review.

Installed register packs provide language evidence. Use the pack and entry ID with a pinned release as the source for an editor-approved Bible decision. Pack installation alone leaves the job's decisions unchanged.

For an installed register citation, use `--verify-pack-source` with `source.ref` in the form `register:<locale>:<variant>:<category>#<entry-id>`. Supply the release manifest SHA-256 in `source.revision` and the pack payload SHA-256 in `source.sha256`. Any stated `source.source_variety` or `source.target_variety` must match the corresponding decision conditions. The CLI and decision receipt report `source_evidence: verified_installed_register_entry` after verification of the currently installed bytes and entry. That stage records the pack citation. The author still sets the editorial scope and the decision's candidate or confirmed status.

Bind the register to the story scene. Store period, locale-specific setting and directional speaker and addressee roles as project conditions when they affect the choice. Use the same keys in the unit mapping and decision scope. A flashback can require period vocabulary while a later scene retains an intentional switch into English. Check the applied directive and the translated line before export.
