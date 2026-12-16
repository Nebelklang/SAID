---
name: said-start
description: Inspect or resume SAID jobs.
---

Choose the smallest matching task. For a new session run the first check. Use the second command only for an existing text job, replacing project with its folder. If the job already exists, resume from its reported state. Never initialize over it. Read AGENTS.md for routing and stop on conflicting revisions.

```sh
said agent check
said text status --job project
```
