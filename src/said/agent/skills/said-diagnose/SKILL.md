---
name: said-diagnose
description: Check the local SAID setup.
---

Run doctor and the agent check first. Use the remaining checks only with a real source root or game profile. Replace sample paths. If a check fails, capture the first error, affected operation and version. Remove private paths and session data. A missing optional renderer need not block an unrelated text job.

```sh
said doctor
said agent check
said agent lint-language --root release-source
said game profile validate --file profile.json
```
