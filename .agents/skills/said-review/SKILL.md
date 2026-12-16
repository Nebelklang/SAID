---
name: said-review
description: Recheck changed listening files and blind decisions before exporting a verdict.
---

A replaced WAV invalidates the earlier decision. Check the current binding, then repeat listening before any export.

Use existing listening material. Replace comparisons with its actual folder. Check state first. Start one local server only if needed. Listen to the same segment at matched levels and record the actual listener decision. When a file changes, repeat the comparison. Export only on request. Never invent a listening verdict.

Loopback review reveals blind keys after a current decision bound to path and decoded PCM.

```sh
said review serve --root comparisons
said review state --root comparisons
said review export --root comparisons
```
