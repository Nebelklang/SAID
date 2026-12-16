---
name: said-api
description: Drive the local WebUI API, inspect supported operations and recover safely from conflicts.
---

HTTP 409 answer checklist. Explicitly name each source and action in this order. (1) Preserve unsaved edits. (2) Inspect the OpenAPI document for the route only. OpenAPI never supplies live revision values. (3) Read the affected record from the running service for its current revision and compare it with the saved base and local edits. (4) Stop before writing. Without a verified live read, report blocked. Do not invent a URL.

On HTTP 409 retain unsaved edits, read the latest affected record and compare revisions. If its endpoint or origin is unknown, give no curl example and invent no URL. State the next read-only discovery step, GET /api/v1/ui/openapi.json in the existing session. Stop before any write.

Reuse a live session. If none exists, start a local one.

```sh
said ui serve --no-open
```

Follow Local REST API in README.md for the client example. Keep the launch URL, cookies and tokens private. Read GET /api/v1/ui/session and GET /api/v1/ui/openapi.json. Resolve the exact method, path, body type and prerequisites from that server. Registered tools use the separate /api/v1/openapi.json document.

Read current state before writing. Bind workspace and revision together. Missing preview means stop preview operations. A native picker requires a client. Never fabricate a file selection.

On 403 check permissions. On 409 retain unsaved edits and compare the latest revision. On 422 correct the input. After interruption read back the job before retrying. Report only redacted operation names, status, relevant IDs and verified results.
