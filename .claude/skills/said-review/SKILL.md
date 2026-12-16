---
name: said-review
description: Compare supplied listening files.
---

Use existing listening material. Replace comparisons with its actual folder. Check state first. Start one local server only if needed. Listen to the same segment at matched levels and record the actual listener decision. When a file changes, repeat the comparison. Export only on request. Never invent a listening verdict.

Loopback review reveals blind keys after a current decision bound to path and decoded PCM.

```sh
said review serve --root comparisons
said review state --root comparisons
said review export --root comparisons
```
