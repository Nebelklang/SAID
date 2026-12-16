# Local workspace interface

Start one local session and open the one-time address printed in the terminal. The browser remembers an explicit interface language, shortcuts and the reviewer name on that origin. Without a saved language, the interface follows an explicit interface language such as `said ui serve --lang en`. The `auto` setting matches the browser language to an installed catalog and uses English when none match. The header selector can override this at any time. The UI language does not change a workspace source or target locale. Each colleague runs their own loopback session and opens an explicitly registered private workspace.

    said ui serve --project project --review-root comparisons --no-open
    said ui status
    said ui serve --review-root comparisons --read-only

A project supplies a text job, a speaker-question receipt, or pipeline receipts. A review root uses the existing comparison-folder format. Media is read inside its registered root. The optional user-managed workspaces.json lives in the SAID data directory.

~~~json
{"workspaces":[{"path":"./project","kind":"project","label":"Pilot"},{"path":"./comparisons","kind":"review","read_only":true}]}
~~~

Relative entries are interpreted from the launch directory. A project can publish pipeline/status.json with schema said.pipeline.status.v1 and stages containing stage, state, receipt, digest, reasons, done, total and elapsed_seconds. Those counters can be reported independently of an estimate. The optional pipeline/gpu.lock.owner.json uses owner, pid and acquired_at. The standalone interface uses the local workspace and does not poll a resource service. An embedded coordinator can supply its own resource-status provider. The browser shows results and can validate a text proposal without writes.

## Import an existing translation project

Start a writable Windows session with the folder picker. Leave project and
review paths unset at launch.

1. Choose **Work type** and open **Import existing project**. Click
   **Choose project folder** and select the original under **Folder source**.
2. For JSON, RESX or subtitles, select the translated file under
   **Previous translation (optional)**. For bilingual CSV, TSV, PO or XLIFF,
   select **Check translations in this file too**.
3. Click **Create preview** or **Preview selection** for multiple sources.
   Confirm **Existing translation language** if shown. Otherwise set **Target language**.

For CSV, TSV, PO and paired JSON or RESX, click **Check return format**.
Reusing a translated JSON or RESX file requires the same unique keys in
both files. Ambiguous target columns, formulas in target cells, fuzzy PO
entries and plurals can block export in the original format.
**Keep unchanged** means you must save the existing translation exactly.
Check XLIFF status and language warnings in the preview. Preserve placeholder
order. Paired SRT and WebVTT layouts require unique matching time windows.
Conflicting speaker labels can block pairing.

Click **Use as source**, verify both languages and click **Create project**.
**Use as draft** copies a suggestion for review. Click **Check**, then
**Save translation**. Once all entries are saved, click **Export translation**.

**Download export** provides standard JSON even when a layout is blocked.
For a copy in the source format, choose **Download original format** when
available. For a JSON pair, **Download target template · JSON** preserves the
second file's order and comments. For paired RESX or subtitles, choose
**Existing translation layout**, then **Download using translated layout**.
Keep the originals unchanged and confirm their folder when prompted.

## Stage estimates

A running stage can publish a `run_id` and an optional `measurement` with that
same `run_id`, the stage's `total`, a stable lowercase `unit` such as
`entries`, and `samples`. Each sample records cumulative `done` and
`observed_at` as Unix seconds. A producer starts a new run and measurement
series after a restart, pause, unit or total change. Only count work in the
declared unit and publish a sample when measuring real progress.

The last four samples must advance in time and work, cover at least ten seconds
within the latest two minutes, and end at the current stage count. The newest
sample must be less than thirty seconds old. If the fastest measured interval
exceeds twice the slowest, the rate is still changing and the estimate is
unavailable. The estimate uses the median of the three interval rates.

The progress API returns `eta_target_at` and `eta_valid_until` as Unix seconds
on portable stage rows. The target is the latest usable observation time plus
the estimated duration of the work remaining at that observation. The existing
`eta_seconds` field is the remaining duration at response time, rounded up to
whole seconds. All three are null when an estimate is unavailable. Clients
calculate the current remaining time from the fixed target and discard it
when the target or the observation's expiry is reached, even without a new
status event.
Paused, blocked, and other non-running states keep their ordinary labels.
Duplicate stage names have no estimate. The top-level `eta_seconds` field
remains for compatibility and is null. A stage estimate cannot determine the
completion time of a multi-stage project.

## Review pages

The review Inbox checks stored listening decisions against current media and evidence for the requested page. The WebUI sets `review_page=1` with `pending=1` on review workspaces. This opt-in filters the checked page, and the total is `null` when the request covers only part of the list. An empty page can have a next page. The existing `pending=1` request and CLI and MCP Inbox status still return an exact open total. Progress counts explicit blocking requests without opening ordinary listening comparisons.

The original-only Play request can specify `window_frames: [start, end]`.
Use an inclusive start, exclusive end, window scope and zero context. Frame
indices use the source WAV's sample rate. The response includes the selected
source frame bounds and their equivalent times. The request keeps using the
current media version and the workspace's normal rules for recording playback.

## Worker control

The project Progress page shows the render queue when a local dispatcher is bound to the workspace. Start opens job intake. Pause closes intake while existing claims finish and can still be renewed and completed. Resume reopens intake, including while claims are finishing. The saved intake state survives a server restart. Launch production stage processes from their CLI or worker. Standalone `said ui serve` shows worker control as unavailable until a dispatcher is integrated.

An attached preview coordinator can expose the current preview job and open its
original/candidate comparison. Rerender creates a separate preview attempt for
the bound take. Previously opened comparisons stay accessible from Workspaces
for the current session. Preview controls operate on the coordinator's
authorized text, reference and recipe. Editorial approval remains a separate
action.

A local coordinator can create `said.ui.processes.ProcessControl(workspace.root, count_live_claims)` and pass it to `said.ui.server.make_server` in the `process_controls` mapping keyed by workspace ID. Every claim path for that dispatcher must call `control.claim(queue.claim, ...)` and share the same coordinator-local state. The coordinator can pass a separate `state_root` when a database has its own lifecycle. The callback commits a reservation before returning and leaves execution outside the control lock. A `None` return means intake is closed and the worker can wait for intake to open. A `JobLockedError` means intake or a reservation is being updated and the worker can retry after contention. The queue retains its usual empty result and lease recovery. `count_live_claims` is a read of unexpired claims. The queue continues to own all job and lease records.

## Bible

Open **Bible** in a registered text project to browse and filter entries by
scope, including franchise, series and work. A writable workspace can import or
edit a snapshot as JSON and revise scoped localization decisions in the editor.
It uses the same Bible and decision records as the CLI. If the records change
in another session, reload them before saving. When a local assistant is
configured, an entry can prefill a question in the assistant panel. Send it
when ready and save any chosen wording through the Bible editor.

## Local assistant

Bind a writable project to one or more local OpenAI-compatible chat endpoints.
Provider entries are operator-managed. The interface displays their labels and
lets the operator select one before sending a message.

    said ui serve --project project --assistant-config assistant.json --no-open

~~~json
{
  "project": "project",
  "providers": [
    {"id": "local", "label": "Local model", "origin": "http://127.0.0.1:8080", "model": "configured-model"}
  ]
}
~~~

The project path is relative to the configuration file or absolute. The origin
must use IPv4 loopback and an explicit port. Set the optional `token_env`
field to the name of an environment variable that contains the provider token.
Use a local inference endpoint that streams text from `/v1/chat/completions`.
On Send, the assistant sends the typed message and recent conversation with
the selected provider. Switching providers starts or resumes that provider's
own context.
Conversation history is stored in the bound project's `assistant/history.json`.
The panel displays up to 250 recent messages and changes. New text approvals
appear as applied changes when they actually replace text in the project
receipt. Approve wording through the normal Inbox action.

## Chat bridge

Register a local stdio MCP server with command said and arguments inbox mcp --project project (use --review-root for listening). The server exposes said_inbox_create, said_inbox_status, said_inbox_show, said_inbox_dry_run and said_inbox_answer. For human-confirmed MCP decisions use an actor such as agent:local+human-confirmed. Reopen or supersede an existing answer using the current version and the winning decision ID. Keep the decision ID alongside the version because either alone cannot authorize a revision.

    said inbox add --project project --file request.json
    said inbox status --project project
    said inbox show --project project --id req-pilot-1
    said inbox answer --project project --id req-pilot-1 --file decision.json

Request records use schema said.inbox.request.v1, request_id, kind, blocking, one target_refs entry, summary and created_by. Optional proposals are text objects. Optional evidence_refs are relative path and sha256 pairs. Adaptation targets are existing text-job unit or question IDs. Speaker targets use the visual question ID, or provide a speaker object with frames, scene, original form of address, and voice scores. For portable listening requests use line:<line-id> when exactly one comparison has that line. Browser links are scoped to the running server and already authenticated browser.

Decisions use expected_version, choice and by, plus text for an adaptation approval, role/confidence/evidence for speaker confirmation, or settings from the listening view. Pass the card binding as input_binding to distinguish changed evidence from concurrent decisions. A revision includes supersedes. A 409 reports the winning decision and leaves the original record intact. The UI and MCP tools use the same local stores. Pending production rework is a human decision in the ledger.

## Find a failed job

Start `said ui serve` and open **Diagnostics**. Filter by job type, errors
or unknown outcome. **View events** opens the timeline for one identifier.
A missing final event can mean a job is still running or it stopped early.
Refresh before retrying. Check its output separately to avoid duplicate work.
Use **Record an issue** if the last screen was confusing, slow or left you
stuck. This saves only a screen category, issue type and time. No automatic
screenshots or free-form notes are recorded. Repeated notifications are limited.

By default, the local diagnostics store records operation categories, steps,
UTC timestamps, elapsed milliseconds and classified issues. Each recorded
step is committed separately. It can survive an interrupted process. A busy,
unwritable or damaged disk can still lose events. Diagnostics never grant
a release approval. A completed step does not verify translation quality.

The main list and individual timelines share one local database under
`diagnostics/events-v1.sqlite3` inside the SAID data directory. Up to 100
recent jobs are visible for seven days. Expired events are removed on later
writes. Up to 30 intermediate steps are recorded per job. Database pages
are capped at 4 MiB. A separate transient journal can occupy additional space.
Set `SAID_DIAGNOSTICS=off` before launch to disable new diagnostic events.
This leaves existing data in place. Other application records are separate.

Only the selected job is included when you confirm and save its JSON report.
Review timestamps and model measurements before sharing it. Do not send the
database, recordings or project files. There is no automatic upload.

### Model observations

For Drama 3, an external adapter has to supply measured routing counters.
An absent measurement is unknown. A measured zero is different. Inspect each
layer separately. The active count is the number of active layer and expert
pairs across the reported layers, never a count of distinct people or voices.
No memory placement is changed by logging.

A compatible benchmark runner can still return its normal list. To add
observations wrap that same list in `records` with `schema` set to
`said.drama3.benchmark.v1` and add a `routing` object in this form.

```json
{"source":"en","target":"de","layers":[{"layer":0,"total":4,"counts":[9,0,null,1]}]}
```

This example is synthetic. Index 1 was observed zero times. Index 2 was
unobserved. Provide one count per expert in the original order and unique
layer numbers. Do not estimate missing values. If sampling is incomplete,
do not generalize to other models, language pairs or projects.
