# Data packs

## Pinned search

Unpack a verified Profiles release into `./catalog`. Obtain the expected
digest of its `SHA256SUMS` from an independent release record. Never derive
the trusted value from the copy you want to check. If it is unavailable,
stop. In PowerShell, search first. Replace the search word with the
franchise for a real project. The example searches a speech register.

```powershell
$pin = (Read-Host 'Trusted SHA-256 of SHA256SUMS').Trim().ToLowerInvariant()
if ($pin -notmatch '^[a-f0-9]{64}$') { throw 'Invalid digest' }
said packs find address --kind register --source ./catalog --sha256 $pin
if ($LASTEXITCODE -ne 0) { throw 'Search failed' }
```

For a franchise search, omit `--kind register`. Match the title, edition
and language. Never guess an ID. Only after approving this specific
example result, run the commands below in the same shell.

```powershell
said packs install register:de-DE:dub:address --source ./catalog --sha256 $pin
if ($LASTEXITCODE -ne 0) { throw 'Install failed' }
said packs list
if ($LASTEXITCODE -ne 0) { throw 'Listing failed' }
said packs verify
if ($LASTEXITCODE -ne 0) { throw 'Verification failed' }
```

Stop on a different release digest, missing ID or failed verification.
Installing a pack does not approve any translation. Update, rollback
and removal are separate operations. Never run them as part of setup.

| Input | Value |
| --- | --- |
| Source | Local release directory or HTTPS base. `--source`, `SAID_PACKS_SOURCE`, or installed source |
| Selection | Exact IDs or repeatable `--kind`. Parent packs follow the selection |
| Store | `SAID_DATA_DIR` |
| Digest | `--sha256` or `SAID_PACKS_SHA256` for `SHA256SUMS` |
| Ed25519 | `--public-key` or `SAID_PACKS_PUBLIC_KEY`. Uses `SHA256SUMS.sig` and `cryptography` |


Dialogue maps and parts are selectable by `dialogue` and `dialogue-shard`. Installing a map loads its profile and index without downloading the dialogue parts. A selected locale part includes its matching core part. Find exact IDs with `said packs find demo --kind dialogue-shard`. [Dialogue maps](dialogue-map.md)

## Private build and take

**Advanced workflow only.** Stop here for the text demo or ordinary
franchise lookup. These commands require a separate private catalog.

```sh
said packs import-private build:demo:demo-build --private-source ./local-catalog
said packs open-private-take build:demo:demo-build --source-root ./local-takes
```

Private catalogs use the same release manifest and inheritance rules, with
`said.profiles.private-index.v1` as the index schema. Keep the catalog local.
Add a record of kind `build`, with ID `build:demo:demo-build` and a JSON
path under `private-builds/`. Give it one parent, the title profile
(`title:demo` here). The title declares the same `build_id` under `build_identity`.
Include the build record and its JSON file in the release checksums.

```json
{
  "schema": "said.private.build.v1",
  "profile": "title:demo",
  "build_id": "demo-build",
  "take": {
    "id": "test-take",
    "path": "scene/take.wav",
    "pcm_sha256": "<64 lowercase hexadecimal digits>"
  }
}
```

The private store is separate from the public selection. Use `--sha256` to
pin the private catalog's `SHA256SUMS`. On each machine, point `--source-root`
at its own directory of already materialized takes. SAID reads and verifies the
one referenced PCM or float WAV and returns its local path and sample identity.
The digest covers the little-endian 32-bit sample rate, channel count and
interleaved float32 samples. The command verifies the declared build binding
through the installed title profile. Game archive verification and extraction
are separate operations.
