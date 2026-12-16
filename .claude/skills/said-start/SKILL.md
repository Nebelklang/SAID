---
name: said-start
description: Resume an existing job without resetting it or inspect its current status.
---

Use the supplied job directory verbatim. For translation changes and export receipts continue with said-text.

Choose the smallest matching task. For a new session run the first check. Use the second command only for an existing text job, replacing project with its folder. If the job already exists, resume from its reported state. Never initialize over it. Read AGENTS.md for routing and stop on conflicting revisions.

```sh
said agent check
said text status --job project
```
