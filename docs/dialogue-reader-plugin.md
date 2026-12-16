# Dialogue reader plugins

A reader supplies local source rows. SAID owns path resolution, locale selection, key hashing, fingerprint verification, duplicate handling and the text cache. The map can name a format, but only the caller can enable installed Python code.

Register a trusted Python package entry point under `said.dialogue.readers` with the exact recipe ID as its name.

```toml
[project.entry-points."said.dialogue.readers"]
example-caption-table = "your_package.captions:read"
```

```python
from collections.abc import Iterable, Mapping
from pathlib import Path
from said.dialogue.readers import SourceText, TextRecord

def read(path: Path, table: Mapping, *, locale: str) -> Iterable[TextRecord]:
    for row in read_local_caption_table(path, locale=locale):
        yield TextRecord(
            key=row.key,
            namespace=row.namespace,
            source=SourceText(value=row.dialogue, window=row.cue_window_ms),
        )
```

`path` is the declared local file inside the installation root. `table` is read-only manifest metadata. `locale` is the canonical requested BCP 47 tag. A multi-locale archive returns rows for that locale only. `SourceText.window` is an optional `(start_ms, end_ms)` pair on the source caption clock. Set `duration_ms` if independently measured, or let SAID derive it from the window. Keep source-specific timing markers out of `value` when they encode presentation timing rather than dialogue. A reader must distinguish malformed or unavailable input from a legitimately empty table. Raise `ValueError` or `OSError` for unreadable assets. Diagnostics must omit dialogue, raw text keys and private paths. Readers access the declared source read-only and do not write text or invoke external services.

For native identifiers, use `key_mode: "opaque_id"` with public `key` plus optional `namespace`. For text-keyed assets, set `key_mode: "hashed_key"` and publish only `kh = raw_key_sha256(native_key)`. The reader still yields raw keys in memory. SAID hashes their exact UTF-8 bytes before joining. Duplicate locators in the same table and locale fail, including ambiguous hashed keys. The reader does not mint dialogue line or occurrence IDs.

For opaque locators in a large archive, an entry point can provide a `readers.LocatorReader(open_table)`. SAID opens the file with the same `path`, read-only `table` and `locale` arguments. The returned object implements `get((namespace, key))` and returns a `SourceText` or `None`. Use the table format `x-<recipe-id>` and the key mode `opaque_id`. This lets the reader load only the archive spans needed by the selected lines.

Activate the installed reader explicitly with `--reader-plugin example-caption-table` on dialogue extraction or source verification. An SDK caller can wrap a record-producing function with `readers.plugin(reader)` and pass it in `Sources(..., registry={format_id: ...})`. Built-in readers stay available. See [dialogue maps](dialogue-map.md) for table declarations and cache behavior.
