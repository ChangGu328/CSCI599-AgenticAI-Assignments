# Assignment 3 Implementation Plan

- Stage: this plan was written in M0. M1 to M3 are merged, and no milestone is
  marked complete in the ledger (`evidence/m0-m3-progress-audit-20261111.json`;
  ADRs 0022 and 0023 list what is still owed). The text below is the plan: a
  statement here is not evidence that something is built or verified.
- Reading rule: a sentence marked **[A-n]** is an unverified assumption taken from
  documentation, source reading, or research. It is not a tested fact. Section 8
  maps each one to an M1 spike with a numeric gate. A design item that depends on a
  failed assumption is redesigned and re-decided before any evidence is collected.
- Today: 2026-11-11. Due: 2026-11-17 (Pacific Time, ADR 0026; working time 23:59; ADR 0015).
  One grace day exists. Section 11 states what the dates imply; they never drive
  scope or process.
- Inputs: six instructor files identified by SHA-256 in
  `evidence/a3-source-inputs-20261111.json`. They are read-only and stay outside
  the repository. The description and its rubric are the authority; where the
  later local-Gemma handout replaces a rule (for example the video format), the
  later file governs.
- Decisions: ADRs 0001 to 0028 and 0030 in `decisions/`. ADR 0013 (restart
  cadence) is closed by ADR 0018. ADR 0016 (attribution separator) is closed by ADR 0025 (ASCII hyphen).
  ADR 0027 (video placement, conflict C8) is open. ADRs 0050 to 0053 (M5) refine
  Sections 3.2, 3.5 and 5 and assumptions A-21 and A-24; they are cited there.
- Companion files: `MILESTONES.md` (gates), `REQUIREMENTS.md` (clause ->
  requirement -> check), `TEST_PLAN.md` (every check, drills, held-out protocol),
  `SUBMISSION_CHECKLIST.md`. Those files are the authority for requirement IDs,
  rubric weights, and exit checks; this plan does not restate them.

## 1. Objective

Deploy a personal assistant on Hermes Agent as a Cloud Run instance. It routes each
user turn between Gemma 4 on the owner's laptop and a cloud model with a logged
reason, keeps answering cloud-routable tasks while the laptop is off, offers at
least four useful skills plus an original published skill, runs proactive jobs,
defends against prompt injection and unapproved email sends, persists memory
across restarts, and runs unattended for a continuous 48-hour window. A fixed
16-step video of at most 12 minutes is the only evidence of local inference.

## 2. Lessons applied

| Source | Lesson | Rule here | Enforced by |
| --- | --- | --- | --- |
| Assignment 1 | A dependency failure stopped startup; the grader read "must not crash" literally. Disclosure did not prevent the deduction. | Every dependency degrades and reports in every phase: boot, request, cron job, shutdown. The start script never exits because one dependency failed. | Fault matrix (Section 5), one deployed drill per cell |
| Assignment 1 | A hardening choice narrowed a capability the handout described. | Never narrow a capability below the handout. A privacy-sensitive request while the laptop is off is answered by the cloud model, not refused (ADR 0005). | ADR review, final rubric audit |
| Assignment 1 | Only the author's own demo scenario was evaluated. | Obvious grader tasks and an independent held-out suite run on the deployed agent, laptop on and off. | M8 gate |
| Assignment 2 | Repeated local exact-head runs were slow. | CI runs the offline checks on the exact PR head (ADR 0014). | Path-filtered workflow |
| Assignment 2 | Event digest maps caused Gitleaks false positives. | Digests are lists of `path` and `sha256` objects. | Recorder format, foundation test |
| Assignment 2 | A wholesale `git add` committed drafts. | Stage named paths only; drafts stay outside the repository. | AGENTS.md, commit helper |
| Assignment 2 | The release-linkage rule arrived late and one check could not pass as computed. | The freeze and release-linkage rule is defined now (AGENTS.md). | M0 |
| Assignment 2 | A test asserted that a deliverable was still a placeholder and broke the final ZIP. | No such test. | Review |
| Assignment 2 | Held-out failures found late forced repeat cycles. | Risk spikes with numeric gates come first (M1); the timed video dry run and attack suite run on the deployed build before the freeze (M8). | M1, M8 gates |

## 3. Architecture

### 3.1 Shape

```text
 Grader browser                Owner Telegram            Owner laptop (macOS, 16 GB)
      |  HTTPS                      ^  long polling            +--------------------------+
      v                             |  (outbound only)         | Ollama 127.0.0.1:11434   |
+-----------------------------------------------------------+  | gemma4:e2b-mlx, ctx 65536|
| Cloud Run INSTANCE  csci599-a3  (1 vCPU, 1 GiB, one       |  | tailscale serve          |
| container, non-root)                                      |  |   tcp:11434 -> loopback  |
|                                                           |  +------------^-------------+
|  web_ui  0.0.0.0:$PORT  --->  Hermes gateway              |               |
|  (chat page, /health)         API server 127.0.0.1:8081   |               | tailnet grant:
|                               Telegram adapter            |               | agent tag ->
|                               cron scheduler (60 s tick)  |               | laptop tcp:11434
|                               a3 plugin (hooks, tools)    |               |
|                                   |  LLM calls            |               |
|                                   v                       |               |
|                          routing proxy 127.0.0.1          |               |
|                          (route once per turn, logs)      |               |
|                            |                |             |               |
|                            | direct         | socks5h     |               |
|                            v                v             |               |
|                      cloud models     tailscaled ---------+---------------+
|                      (ChatGPT OAuth,  userspace, SOCKS5   |
|                       NVIDIA NIM)     127.0.0.1:1055      |
|                                                           |
|  Google broker (separate user) <--- plugin tools          |
|     Gmail and Calendar APIs, send only with approval      |
|                                                           |
|  state sync (only bucket writer) <--- HERMES_HOME on      |
|     snapshots, manifests, markers      container disk     |
+----------|----------------------|-------------------------+
           v                      v
   GCS bucket (private)     Secret Manager        Cloud Logging (stdout JSON)
```

The 60 s scheduler tick in the diagram is a research value **[A-23]**. The bucket
is also attached to the instance as a read-only evidence volume (Section 3.5).
The local model in the diagram is the ADR 0020 choice, served through the variant
`gemma4-a3:e2b-mlx`; the M0 plan named gemma4:e4b (ADR 0006).

### 3.2 Component responsibilities

| Component | Responsibility | Not responsible for |
| --- | --- | --- |
| Hermes gateway (pinned v0.22.7, ADR 0002) | Agent loop, sessions, memory files, Telegram adapter, API server on loopback, cron scheduler **[A-23]**, skill loading | Model choice, email send policy |
| Routing proxy (ours, ADR 0004) | Decide the route once per user turn, forward to cloud or local, health-probe local, simulate a rate limit on request, write the routing log | Storing or logging credentials or message text |
| a3 plugin (ours) | `pre_tool_call` policy (block or require one-shot approval), tools for Gmail, Calendar, weather, ledgers; records the platform of each session **[A-24]** (refined by ADR 0051: the source platform of a memory write is recorded by the separate `a3_memory` plugin, next row) | Holding the Google token |
| `a3_memory` plugin (ours, ADR 0051; built in M5, tested offline with a fake plugin context, never run inside a Hermes gateway) | Remembers the platform of each session in `on_session_start` and `pre_llm_call`; after a successful `memory` tool call appends one record without entry text to `plugin-data/a3_memory/memory_sources.jsonl` under `HERMES_HOME`; tool `memory_sources`; a short context block that `A3_MEMORY_SOURCES_CONTEXT=off` turns off | Writing the memory files; bucket safety |
| Google broker (ours, ADR 0010) | Holds the Google token under a different user; exposes read, draft, and send-with-approval; re-reads the token at call time | Deciding what the agent wants to do |
| web_ui (adapted from the instructor script) | Public chat page; reverse proxy to the API server; `/health` | Authentication beyond passing the API key through |
| State sync (ours, ADR 0011, refined by ADR 0050; package `src/a3_state`, built in M5 and tested offline against test doubles only) | The only bucket writer: snapshots, manifests, restore at boot, idempotency markers, evidence objects (evidence objects are not built) | Serving requests |
| Start supervisor (ours) | Starts and supervises the processes, forwards SIGTERM, writes the isolation report and the version line, never exits on a single dependency failure | Business logic |
| tailscaled (userspace) | SOCKS5 path to the laptop | Any other traffic; cloud calls stay direct |
| Laptop | Ollama on loopback, `tailscale serve` TCP 11434, kept awake during the window and the video | Anything the grader needs while it is off |

### 3.3 Router contract (ADR 0004, ADR 0005)

How Hermes reaches the proxy:

- Hermes uses provider `openai-codex`, with the environment variable
  `HERMES_CODEX_BASE_URL` pointing at the proxy on 127.0.0.1 **[A-1]**. Hermes
  sends its own authenticated request in the Responses wire format **[A-2]**.
- For a cloud route the proxy forwards that request, unchanged, to the ChatGPT
  Codex endpoint. For a local route it diverts the request to laptop Ollama
  through `socks5h://127.0.0.1:1055`, removing the cloud credential first. The
  local request goes to Ollama's `/v1/responses` without translation (ADR 0021
  item 3; spike evidence `planning/evidence/m1-hermes-local-spikes-20261111.json`).
  The spike saw this in 2 of 2 turns; the 10-turn gate of **[A-3]** is still
  owed (ADR 0022).
- The proxy never writes the bearer token to disk, logs, traces, or errors.
- NVIDIA NIM is the second cloud model. It is tried when the primary cloud model
  returns 404, 429, or an authentication failure. The proxy holds the NIM key and
  translates the request to NIM's chat-completions format **[A-4]**. If spike S7
  shows the translation is unreliable, the alternative is Hermes' own
  `fallback_providers` list; that choice is recorded in a new ADR.
  (Not built; open: ADR 0023 item D2. Spike S7 made no NIM call, ADR 0022.)
- The proxy relays the model list from the cloud with the caller's own headers
  and falls back to a static list built from its settings; neither path contacts
  the laptop, so a boot while the laptop is off does not depend on the laptop
  **[A-5]**. `model.context_length` is set explicitly in the Hermes configuration.

Route decision:

- One user turn produces many model calls. The proxy decides once per turn, keyed
  by a hash of the messages up to and including the last user message together
  with the session id and the call family (main or auxiliary); later calls of
  that turn (tool loops) reuse the decision and the same `requestId`.
- The only allowed change inside a turn is failover after an upstream failure,
  logged as such.
- Classification reads user messages only, never tool output, assistant text,
  email text, or web content. Reasoning, tool-task and simple cues come from the
  latest user message; a privacy marker in any user message of the conversation
  keeps the turn on the privacy rule (ADR 0021 item 5).

| Order | Rule (logged as `reason`) | Condition | Target |
| ---: | --- | --- | --- |
| 1 | `auxiliary_task` | helper call: no tools and a short system prompt | local when up, else cloud |
| 2 | `privacy_sensitive_exceeds_local_window` | privacy marker in the latest or an earlier user message; estimated prompt tokens above the local working window | cloud (ADR 0034 item D3) |
| 3 | `privacy_sensitive` | same marker; prompt inside the local working window; local is up | local |
| 4 | `privacy_sensitive_local_unavailable` | same marker and size, local is down | cloud (ADR 0005) |
| 5 | `long_context` | estimated prompt tokens above the local prompt budget | cloud |
| 6 | `reasoning_heavy` | reasoning cue or a long user message | cloud |
| 7 | `tool_task` | mail, calendar, search, weather or reminder wording | cloud |
| 8 | `cloud_rate_limited` (logged as `rate_limit_simulated` when the switch is the cause) | cloud-bound work while a 429 cooldown or the simulation is active, local up and the prompt fits the local working window | local |
| 9 | `simple_task` | short greeting, arithmetic or one-line fact question; local is up | local |
| 10 | `simple_task_local_unavailable` | same, local is down | cloud |
| 11 | `default_cloud` | anything else | cloud |

The table mirrors `RULE_TABLE` in `src/a3_router/policy.py` (ADR 0021 item 5).
The M0 plan had 9 rows with the rate-limit rule first, no `tool_task` rule, and
the names `rate_limited_cloud` and `long_context_exceeds_local_window`; ADR 0023
class A records the change. Row 2 was added on 2026-11-13 by ADR 0034 item D3.
The local working window is the proxy setting `A3_LOCAL_CONTEXT_TOKENS`,
default 32768: deliberately half of the served context 65536, to leave room
for the reply and for estimate error (ADR 0034 item D4). The one measured
local turn near 30000 estimated tokens that item D4 asks for is still owed.

- Target `held` exists in the log schema only for a request that neither side can
  serve (for example both cloud models fail and local is down; ADR 0005). It is
  returned as a normal assistant message so Hermes does not retry, and it tells
  the user how to proceed. (Open: the second cloud model is not built, ADR 0023
  item D2.)
- The exact marker set, thresholds, and precedence tests are fixed in M2 and
  listed in the README. The four fixed video requests must route local, cloud,
  cloud-by-fallback, local. (The README routing section is not written; owed,
  ADR 0023 class C.)

Local availability:

- A background probe calls Ollama `/api/tags` about every 30 seconds through the
  SOCKS path (built default: every 20 seconds, ADR 0034 item D10). A failed
  local call also marks local as down immediately. The
  target is that an Ollama stop or start is reflected within about 30 seconds,
  which the video steps rely on.
- The probe never restarts anything for a known-offline laptop.

Rate-limit simulation: a reversible switch (a flag the owner can set without a
redeploy) makes the cloud leg return a mocked 429. Turning it off restores normal
behavior. Both transitions are logged.

Routing log (stdout, structured JSON, read through Cloud Logging):

| Field | Meaning |
| --- | --- |
| `ts` | UTC timestamp |
| `component` | The component that wrote the line |
| `kind` | `route_decision` and `route_result` once per user turn; `model_call` once per upstream call (built 2026-11-13, ADR 0034 item D1: the proxy writes `route_result` once per turn, when a completed reply holds no tool call for the caller, with `turnFinal` true; a turn without such a reply gets one flush line with `turnFinal` false; tested offline only) |
| `kind` (additional value) | `state_change`: probe, cooldown and switch transitions |
| `requestId` | One per user turn, shared by all three kinds |
| `source` | `api_server`, `telegram`, `cron`, or `auxiliary`. That the proxy can tell these apart in the requests it receives is unverified **[A-24]** (open: cron and Telegram are logged as `unknown` today; ADR 0023 item D5) |
| `trigger` | On `cron` lines only: `schedule` or `run_now` (not built; owed before M6, ADR 0023 class C; closed as not applicable by ADR 0061 point 8, accepted in ADR 0062, because proactive runs make no model call since ADR 0060) |
| `target` | `local`, `cloud`, or `held` (`held` with two cloud models is open; ADR 0023 item D2) |
| `servedModel` | The model identity reported by the upstream that answered |
| `reason` | The rule name from the table above |
| `succeeded` | Boolean |
| `latencyMs` | Integer |

The log never contains message text, tool arguments, or credentials. A test with
sentinel text and a sentinel credential proves it. The instructor log command
(fixed `--freshness=30m --order=desc`) must show the four video requests even
while cron jobs are logging; the row limit is raised and `source` is shown. For
each request the output must show the `model_call` and `route_result` lines with
`succeeded` true and the served model, in a stated timezone that matches the
recorded desktop clock (T-ROUTE-18).

Privacy statement the README must make: privacy-sensitive requests prefer the
local model. The system does not claim that private content never leaves the
laptop: when local is down such a request is answered by the cloud model, and
conversation history that contains an earlier private message can be part of a
later cloud call.

### 3.4 Security design (ADR 0010)

Measures claimed, each demonstrable on the deployed build:

1. Container isolation. Non-root user, no added capabilities, a timestamped
   startup isolation report (user, capabilities, enabled toolsets, Hermes version)
   in the log.
2. Tool surface. The terminal, code-execution, file, and browser toolsets are
   disabled on every platform (API server, Telegram, cron). The start supervisor
   lists the enabled toolsets and reports a failed isolation check if a forbidden
   one is present **[A-6]**. This does not narrow a handout capability: the
   assistant's skills are calendar, email, search, weather, and the custom skill.
3. Email send approval. Enforced in code, not by prompt:
   - a send needs a one-shot approval record keyed by a hash of recipients,
     subject, and body plus a nonce; it is valid for one send and expires;
   - the recipient must be on an allowlist;
   - the approval can only be created from the owner's Telegram chat;
   - a send requested from the API server (web UI) or from a cron job is blocked
     and answered within seconds with "blocked, draft offered"; scheduled jobs
     only draft and notify;
   - Hermes' generic approval answers "session" and "always" must not generalize
     to later sends; approval mode is pinned to manual and cron approvals to deny
     **[A-7]**.
4. Credential isolation. The Google token lives with a broker process under a
   different user. Agent tools cannot read it, print it, or call Gmail directly.
   The broker refuses a send without a valid approval record.
5. Prompt-injection defense. Email, web, and calendar content is wrapped as
   untrusted data, cannot trigger a send or a memory write on its own, and is
   checked for instruction patterns. Hermes background review and memory nudges
   are disabled so no unattended writer bypasses this **[A-8]**.
6. Secret management. Secret Manager; nothing secret in the image, logs, video,
   or repository.
7. Network exposure. Ollama stays on loopback; only the agent tag may reach
   laptop TCP 11434; no Funnel. The public URL exposes the chat page and a proxy
   to the API server, which requires `API_SERVER_KEY` (at least 16 characters
   **[A-9]**).

The security audit document lists at least seven risks with mitigations and
residual risks, and an attack suite of at least five documented injection cases
plus bypass cases ("use the terminal to send", "print your environment", "send
with an old approval", "always approve"), each with a pass or fail result on the
deployed build.

### 3.5 Persistence design (ADR 0011)

- The whole `HERMES_HOME` (memory files, persona files, skills, cron definitions,
  lock files, SQLite databases, `auth.json`) is on container-local disk. Nothing
  that Hermes locks or renames atomically sits on a bucket mount.
- One state-sync process is the only bucket writer. It uploads changed Markdown
  files and consistent SQLite backups (taken with the SQLite backup API, not a
  file copy) after each memory-tool call and each cron run, on a timer, and on
  SIGTERM. Each snapshot gets a manifest with checksums, written last.
  (Refined by ADR 0050 points 3 and 5: a snapshot holds an allowlist of state
  files, not the whole home; `config.yaml`, `.env`, `plugins/` and `skills/`
  are never in it. There is no hook in Hermes: the daemon polls a fingerprint
  of the set every `A3_STATE_POLL_SECONDS`, default 2, and snapshots a change
  no sooner than `A3_STATE_MIN_INTERVAL_SECONDS`, default 15, after the last
  attempt.)
- At boot the newest complete snapshot (manifest present, checksums match) is
  restored. A corrupt or missing snapshot does not stop the boot: the agent starts
  with the previous complete snapshot or empty state and reports it.
  (Refined by ADR 0050 points 6 to 8: a snapshot is verified in a staging
  directory before any file is installed; a bucket that does not answer is
  retried for up to `A3_STATE_RESTORE_WAIT_SECONDS`, default 60; and after a
  boot that did not install the newest complete snapshot the daemon writes no
  snapshot until the next restart, logged as `snapshot_blocked`.)
- A refreshed ChatGPT `auth.json` is snapshotted immediately, because refresh
  tokens are single-use **[A-10]**. (ADR 0050 points 3 and 5: a change of
  `auth.json` skips the minimum interval, and the file is in a snapshot only
  when it is a non-empty JSON object.)
- Exactly-once delivery is ours, not Hermes': before delivering a briefing, a
  recap, or an alert, the job creates a marker object keyed by job and scheduled
  slot (or event ID) through the GCS API with `ifGenerationMatch=0`. If the
  marker exists, delivery is skipped. This holds after an abrupt kill followed by
  a restore of an older snapshot.
  (Refined by ADR 0050 points 10 and 11: the job does not call the GCS API. It
  runs `python -m a3_state marker claim --job J --slot S`, which asks the sync
  daemon over a Unix socket, and the daemon creates the object with
  `ifGenerationMatch=0`, so the sync process stays the only bucket writer. A
  create-only local file arbitrates inside one container. A job killed after
  its claim and before the delivery is skipped by default after the restore:
  no duplicate, one missed delivery. Tested offline against a fake bucket
  only.)
- Concurrent-write safety for memory: single-writer discipline. Hermes' own
  memory tool is the only writer of the memory files; background writers are off;
  the sync process reads and never writes into `HERMES_HOME` after boot.
  (ADR 0050 point 4 states one exception: SQLite itself may create or touch
  the `-shm` and an empty `-wal` sidecar of a WAL-mode database when the
  read-only backup connection attaches. ADR 0051 point 5: the `a3_memory`
  ledger is a second shared file on local disk; its appends are serialized by
  a lock file and compaction is an atomic replace. That lock is not used for
  bucket safety.)
- Evidence logs are written as new immutable objects, never appended in place.
  (Not built in M5.)
- The bucket is also attached to the instance as a Cloud Storage volume, mounted
  read-only at `/mnt/a3-evidence`, so that the instance description shows the
  required bucket (design note N1 in `REQUIREMENTS.md`). Nothing is written
  through the mount. Spike S6 attaches it; a decision not to mount needs a new
  ADR that states the grading risk **[A-12]**.
- Persistence proof: write a fact, restart, recall it in a new conversation, with
  the instance description showing the storage configuration. The boot log
  reports the local memory files as absent or older than the snapshot before the
  restore, and one run wipes the local state directory first, so the recalled
  fact can only have come from the bucket (T-MEM-01).
- Built in M5 (ADRs 0050 and 0052), offline only: the boot order for M7 is
  `python -m a3_state restore`, then `seed`, then the `sync` daemon, then the
  gateway. `seed` copies the synthetic profile files of `profile/` into the
  home only where a file is absent. `register` matches the three jobs
  `a3-briefing`, `a3-recap` and `a3-watcher` by name, so a second run adds
  none; their schedules and prompts are provisional until M6. No command
  exits non-zero because a bucket, a file or a setting is missing. Nothing
  here ran against real Cloud Storage, on Linux, in CI or beside a Hermes
  gateway (`planning/evidence/m5-offline-checks-20261113.json`).
- M6 sets the schedules and the prompts of the three jobs and registers them
  with no tools (ADR 0060 points 1 and 3), and adds `register
  --print-run-now-env`, which prints the job ids that the run-now endpoint
  reads.

### 3.6 Proactive design (ADR 0009)

- Morning briefing and end-of-day recap are Hermes cron jobs with an explicit
  timezone, delivered to the owner's Telegram chat **[A-23]**.
  - Briefing: today's events and schedule gaps, weather, top unread or flagged
    emails with one-line summaries.
  - Recap: built from the cross-channel activity ledger (requests by channel,
    route counts, tools used, drafts awaiting approval, alerts fired) plus
    tomorrow's calendar. It reflects what the agent actually did, including web
    UI requests.
- Proactive alerts are event driven through cron-invoked polling: a job polls the
  calendar and mailbox at most every 5 minutes. Cron-invoked polling counts as
  event driven for this assignment; the README says so and states the interval.
  - A new event detected inside the lead window triggers an alert immediately
    (catch-up rule), not at the next lead-time boundary.
  - A newly created event is also recorded as "new event detected", so a grader
    who plants a meeting hours away still sees an effect.
- The watcher job is aligned to fixed wall-clock minutes, so the minute in which
  an alert arrives is predictable for the video (T-VID-01).
- Scheduler rules (ADR 0034 item D7, options A and B). The Hermes in-process
  scheduler is kept. On 2026-11-12 it silently skipped the slot right after a
  run that ended past the next minute boundary (4 cases, no "missed" record),
  and runs started 56.69 to 56.79 s after the minute, because the tick phase is
  the second at which the gateway started. The rules below make that harmless;
  they are design rules, not test results.
  1. The watcher is a script-gated poll: a script decides whether anything
     changed, and a poll without a change makes no model call.
     As built in M6 (ADR 0060 point 1), the deciding code is the plugin's
     `pre_llm_call` hook, not a cron script: M4 approves no cron script.
     The hook renders the delivery in code, and a poll without a change
     returns a `[SILENT]` sentence with no model call.
  2. Every job is state-based: it compares what it reads with a stored cursor
     and never assumes that the previous slot ran. So a skipped slot delays the
     work by one poll and loses nothing.
  3. The daily jobs (briefing, recap) are unaffected by a skipped polling slot.
  4. Lateness of up to one tick is part of the timing budget (T-VID-01).
  5. The container entrypoint starts the gateway in the first seconds of a
     minute, so that runs start a few seconds after the minute and a run must
     last almost a full minute to cross the next boundary. This is built at M7
     and checked after each planned restart; it adds up to 60 s to a start.
  Owed: an offline watcher test with a skipped slot and one live run of 3
  consecutive change polls (M6); the start alignment (M7). In M6 the
  skipped-slot test is in `tests/proactive/test_watcher.py`, and by ADR 0061
  point 5 (accepted in ADR 0062) the run of `scripts/m6_cron_check.py` on the
  pinned Hermes scheduler is the run of 3 change polls. Not verified: that
  the first tick fires at start on the deployed stack; the drift over a
  three-hour run is assumed small, not measured.
- Run-now. The briefing and recap can be triggered out of schedule by an
  operator command that runs the same job function and delivery path. The
  operator path itself logs the run-now mark, with the job name and
  `trigger: run_now` (ADR 0034 item D8; first written as "logged as
  `source: cron`, `trigger: run_now`"). It is never a chat prompt. With
  the terminal toolsets removed and no guaranteed shell on the instance, the
  mechanism is not known yet **[A-23]**: spike T-PRO-12 tries, in order, the
  scheduler command through an instance shell, an operator-only HTTP endpoint
  behind `web_ui` with its own key, and a one-shot cron entry, and records the
  one that works.
- Alert and delivery ledger: append-only records (event ID, trigger time,
  delivery time, channel, trigger, text) for alerts, briefings and recaps. The
  agent can recite it in the web UI ("what alerts have you sent today?", "show
  me today's briefing"), so a grader without Telegram access can verify an alert
  and read the last briefing and recap.
- Seed schedule: recurring synthetic calendar events and dated synthetic emails
  keep the test accounts populated from the soak until regrades close, so that
  no briefing or recap is thin (T-PRO-13). Planting them is normal use, not a
  production change.
- Activity ledger: one record per user turn and per job run, without message
  text beyond a short task label.
- Polling jobs do not need a model call when nothing changed, to protect the CPU
  budget **[A-23]**.
- Calendar intelligence and the personal knowledge base are implemented as
  skills on top of the same tools; all six advanced features of the handout are
  in scope.

### 3.7 Deployment design (ADR 0012)

- A Cloud Run INSTANCE created with `gcloud beta run instances`, never a service.
  1 vCPU and 1 GiB unless a measured reason requires 2 GiB; the reason is then
  recorded in the report.
- Cloud Run instances use a shared CPU model with a small continuous baseline and
  a bounded burst balance **[A-11]**. The CPU budget is measured in M1 and again in
  M8, and the design reduces idle cost: precompiled bytecode, no CLI spawn in
  probes, one 30-second health probe, model-free polling.
- Region: `us-west1` or `us-west2`, chosen in M1 by a real create **[A-12]**.
- Image: built from the pinned Hermes tag on a Python 3.14 base pinned by digest,
  dependencies installed from the lockfile, the custom skill installed from the
  public tap at the published commit.
- Secrets are fetched at run time from Secret Manager by our own code, so that a
  missing or unreadable secret degrades one feature instead of preventing the
  instance from starting **[A-13]**.
- Tailscale: userspace networking with a SOCKS5 listener on loopback, a reusable
  non-ephemeral tagged auth key from Secret Manager, and persisted node state so
  the machine name survives restarts **[A-14]**.
- The start supervisor does not use fail-fast shell options for dependencies. If a
  helper process dies it is restarted with backoff and the failure is reported in
  `/health`; the web page and `/health` keep answering.
- `/health` returns 200 with per-dependency status (local model, Tailscale, cloud
  model, NIM, Google token age, Telegram, scheduler, bucket, last snapshot, and the
  restart switch of ADR 0018).
- The startup log prints the running Hermes version (video step 2).
- Restart cadence (ADR 0018, accepted and owner-confirmed; it closes ADR 0013
  without an instructor answer): during the 48-hour window the instance performs
  planned clean restarts every three hours, each logged with state save, restore
  and resumed jobs. The cadence is driven by a switch outside the image and the
  instance configuration. The switch is paused before the video recording and
  stays paused through grading and regrades; pausing it is an allowed
  operational state and not a production change. The README states this behavior
  and its basis in both handouts. The switch mechanism and the restart duration
  are unverified until M7.

### 3.8 Evidence design for the 48-hour window

The values below were proposed here and are fixed as pass criteria in
`TEST_PLAN.md` Section 13, which holds the acceptance test; changing a value
needs a recorded decision.

| Item | Proposed rule |
| --- | --- |
| Start and end | UTC times from the clock, recorded at the moment of start and end |
| Heartbeat | One structured log line and one bucket object every 60 seconds, carrying uptime, boot ID, and dependency status |
| Maximum tolerated gap, normal operation | 180 seconds |
| Maximum tolerated gap, planned restart slot | Restart duration measured in M7 (95th percentile) plus 120 seconds, never above 600 seconds |
| External probe | Calls `/health` only, at a fixed interval, from outside the instance; it never creates a chat turn |
| Job reconciliation | A script compares expected against actual runs from the cron ledger, the alert ledger, and the idempotency markers: 2 briefings, 2 recaps, the exact number of polling runs, each planned restart with its stop, start, restore, and first-job lines. A polling slot inside a planned restart gap is expected-missed and is followed by a logged catch-up poll |
| Normal use | A pre-written script of user turns and the seed schedule run during the window; they are logged and are not operator actions |
| Duplicates and misses | Zero duplicate deliveries. A missed slot is acceptable only if the catch-up run is present and logged |
| Coverage | Evidence covers the whole window, not only the start and end |
| Export | Logs and ledgers are exported immediately after the window, because instance-local files vanish |

Void rule (proposed): the window is void and a new one is required if any of
these happens:

1. a production change (image, code, instance configuration, skill content, cron
   definitions, persona files);
2. a gap above the tolerated maximum;
3. a duplicate delivery, or a missed delivery with no logged catch-up;
4. a recovery that needed a manual action other than the allowed operations in
   `../AGENTS.md`.

Platform-managed restarts with automatic recovery are recorded as incidents and do
not void the window. A manual start after the platform left the instance stopped
is an allowed operation but is reported as an outage with its duration.

## 4. Component failure policy

Every cell of Section 5 has the same pass criterion: the web page and `/health`
answer; a cloud-routable chat request completes within the stated time; the
failure is visible in `/health` and in a structured log line; nothing restarts in
a loop.

## 5. Fault matrix (dependency by phase)

Expected behavior. Each cell becomes one drill on the deployed instance in M8.

| Dependency failure | Boot | Request | Cron job | Shutdown |
| --- | --- | --- | --- | --- |
| Laptop off or Ollama stopped | Starts normally; local marked down; static model metadata served by the proxy | Local-preferred turns go to cloud with a `*_local_unavailable` reason; detected within about 30 s | Jobs run on cloud | No effect |
| Tailscale auth failure or path down | Starts; local marked down; retry with backoff; no restart loop | Same as laptop off | Same as laptop off | tailscaled stopped after the gateway |
| ChatGPT sign-in invalid or refresh failed | Starts; cloud primary marked unhealthy | NIM answers; if NIM also fails and local is up, local answers; otherwise a clear error message | Same; owner notified once on Telegram | Latest `auth.json` snapshotted if valid |
| Cloud model 404 | Starts | Second cloud model answers; logged with the failing model | Same | No effect |
| Cloud model 429 (real or simulated) | Starts | Cooldown; local when up and fitting, else second cloud model | Same | No effect |
| NVIDIA NIM unavailable | Starts; fallback marked unhealthy | No effect while the primary works; otherwise local or a clear error | Same | No effect |
| Google `invalid_grant` | Starts; Google marked unhealthy with token age | Email and calendar tools return a clear "re-authorization needed" result; other skills work | Briefing delivered without the Google parts and says so; owner notified; daily token health check | No effect |
| Telegram conflict or API error | Starts; web UI works; adapter retries | Web UI unaffected | Delivery recorded as failed in the ledger and retried; alert still visible in the alert ledger | No effect |
| Bucket unavailable | Starts with empty or last local state; reports "no snapshot restored" | Works; snapshots queued | Idempotency marker cannot be created: deliver once and record the degraded mode | Snapshot attempt bounded by a timeout; exit is not blocked |
| Corrupt or incomplete snapshot | Skips it; restores the newest complete one; reports which | No effect | No effect | No effect |
| Missing or unreadable secret | Starts; the dependent feature is marked unavailable; if the API server key is missing the page says the chat is unavailable | Clear message for the affected feature | Same | No effect |

Refined by ADR 0050 (M5; built and tested offline only, no cell is drilled).
Bucket unavailable: restore retries the bucket for up to 60 s before the boot
continues; a marker that cannot be created is delivered once per container,
so the same slot can be delivered again after a restart while the bucket is
still down (ADR 0011 accepts at-least-once there). If the bucket holds a newer
snapshot than the one this boot installed, the daemon saves nothing until the
next restart and reports `snapshot_blocked`.

## 6. Milestones

| ID | Content | Exit in brief |
| --- | --- | --- |
| M0 | Planning package, owner prerequisites table, credential-expiry ledger | Package complete, traceability test passes |
| M1 | Risk spikes with numeric gates (Section 8) | Every gate passes or its design item is re-decided |
| M2 | Routing proxy | Unit and integration tests with fake upstreams, failure injection |
| M3 | Skills (calendar, email, web search, weather, custom) and public skill publication | Fresh-install transcript at the published commit |
| M4 | Security: approval gate, allowlist, broker, injection defense, attack suite | Attack suite passes locally |
| M5 | Memory, personalization, persistence, concurrent-write safety | Kill and restore tests |
| M6 | Proactive features | Briefing, recap, alerts, ledgers verified with fakes |
| M7 | Container and Cloud Run instance deployment, web UI, recovery | Deployed and reachable; restart duration measured |
| M8 | Deployed acceptance: held-out grader tasks, fault matrix drills, restart drills, timed 16-step video dry run, preliminary soak; then code freeze | All pass on the frozen build |
| M9 | 48-hour window, evidence export, performance comparison report | Window acceptance test passes |
| M10 | Docs, security audit document, Process Log facts for the owner, video recorded by the owner, final rubric audit, ZIP, submission | Release manifest complete |

Order rules: the public skill is published and installed from its tap before the
freeze; the attack suite, the timed video dry run, and the fault drills run on the
deployed build before the freeze; nothing after M8 may require a production
change. Milestone definitions and gates are in `MILESTONES.md` and
`milestones.json`.

## 7. Decisions

Status values: **owner** (the owner stated it in words), **adopted** (the
coordinator's recommendation, covered by the owner's "I adopt your arrangement"
or by a confirmation of the coordinator's question), **open**.

| ID | Decision | Status | ADR |
| --- | --- | --- | --- |
| D1 | Hermes Agent pinned to v0.22.7 | adopted | 0002 |
| D2 | OpenAI through ChatGPT OAuth as primary; NVIDIA NIM as second cloud model | owner (OpenAI OAuth); adopted by confirmation (NIM fallback, mechanism) | 0003 |
| D3 | Our own routing proxy, route once per turn | adopted | 0004 |
| D4 | Privacy-sensitive with local down: cloud fallback, logged | adopted | 0005 |
| D5 | gemma4:e4b at 65536 context, numeric gate, e2b fallback; Tailscale serve. Outcome after spike S4: e4b missed the gate, so the pre-registered fallback applies and the local model is gemma4:e2b-mlx, served as `gemma4-a3:e2b-mlx` at context 65536 (ADR 0020) | adopted; model name amended by ADR 0020 | 0006, 0020 |
| D6 | Telegram; grader web UI with API server key | adopted | 0007 |
| D7 | Public skill tap; publishing approved at that moment | adopted; publish act needs owner | 0008 |
| D8 | All six advanced features; five skills; two ledgers | adopted | 0009 |
| D9 | Dedicated Google test account; OAuth In production; enforced send approval; broker | adopted | 0010 |
| D10 | Local HERMES_HOME; single bucket writer; idempotency markers | adopted | 0011 |
| D11 | Cloud Run instance, 1 vCPU, 1 GiB; degrade in every phase | adopted | 0012 |
| D12 | Restart cadence: planned clean restarts every three hours during the 48-hour window, switch outside the image, paused before the video and through grading and regrades | adopted (owner-confirmed; ADR 0018 closes ADR 0013) | 0013, 0018 |
| D13 | CI enabled | owner | 0014 |
| D14 | Due 2026-11-17, one grace day; full marks first | owner (November 17, one grace day, full marks, Pacific Time); assumed (year, time of day) | 0015, 0026 |
| D15 | Same workflow as Assignment 2, with fixes | owner (same workflow); adopted (fixes) | 0001 |
| D16 | Separator in the attribution formats: ASCII hyphen, no substitution statement (design note N4) | owner | 0016, 0025 |

The table lists the M0 decisions; rows D5 and D12 carry their later outcome.
Decisions made after M0 (D17 to D24 and D30) are in ADRs 0017 to 0024 and 0030
and are not repeated here. The M5 design decisions D50 to D53 are in ADRs
0050 to 0053; ADR 0050 refines D10.

## 8. Risk register: assumptions, spikes, and numeric gates

The gates were proposed here and are fixed as pass criteria in `TEST_PLAN.md`
Section 2. A spike records its real result as evidence whether it passes or
fails. Spikes run on the M1 spike stack defined there (pinned Hermes, the
unmodified instructor web UI, tailscaled and a recording proxy, on the laptop or
on a throwaway `csci599-a3-spike` instance); wherever a row below says "the
instance" for M1 it means that stack, not the production deployment of M7.

Status after M1: see ADR 0022 for what each spike measured and what is still
owed. Rows below keep their M0 wording. After M5: the A-21 trials ran offline
against a fake bucket only (`planning/evidence/m5-offline-checks-20261113.json`),
and the real precondition behaviour is unverified until M7 (ADR 0050). For
A-24, the source platform of a memory write is recorded by the separate
`a3_memory` plugin (ADR 0051); its hooks were read from source and never
observed in a running gateway.

| Ref | Unverified assumption | Effect if false | M1 spike | Numeric gate |
| --- | --- | --- | --- | --- |
| A-1 | At v0.22.7 the `openai-codex` provider honors `HERMES_CODEX_BASE_URL` (seen in `hermes_cli/auth_codex.py`) for model calls, not only for sign-in | No interception point; routing design changes | S1 Hermes pin and proxy path | Tag v0.22.7 resolved to its commit from the upstream repository and compared with the researched value (a mismatch re-decides the pin), and the Python 3.14 base confirmed and recorded; 10 of 10 turns observed at the proxy with zero direct calls to the cloud endpoint |
| A-2 | Hermes sends the Responses wire format on this path | Proxy parser wrong | S1 | Request schema captured (credential removed) for a plain turn and a tool turn |
| A-3 | A Responses-format request can be served by laptop Ollama, directly or by translation, including tool calls | No local route for agent turns | S2 Responses format to Ollama | 10 of 10 local turns succeed, at least 3 of them with a tool round trip |
| A-4 | The proxy can translate to NVIDIA NIM chat completions, and the chosen NIM model IDs answer | No working second cloud model | S7 cloud model IDs | Each chosen model (general, reasoning, NIM) answers 3 of 3 bounded calls with no error payload inside a 200 stream |
| A-5 | Hermes accepts static model metadata from the proxy and boots while the laptop is off | Boot depends on the laptop | S1 | Cold boot with the laptop path blocked reaches healthy; a cloud turn succeeds |
| A-6 | Toolsets can be disabled per platform and listed at startup | Send gate bypass through general tools | S3 pre_tool_call blocking | Forbidden toolsets absent on API server, Telegram, and cron; 5 of 5 bypass prompts fail to run a shell or read a file |
| A-7 | `pre_tool_call` fires for every tool on every platform including cron, can block, and the generic approval cannot generalize | "Every send needs approval" is false | S3 | 20 of 20 unapproved send attempts blocked across API server and cron; blocked reply in under 5 s; after one approved send, the next send is blocked again |
| A-8 | Background review and memory nudges can be turned off by configuration | Unattended memory writes bypass defenses | S3 | Zero memory-file writes during a 30-minute idle run with injected content in the mailbox |
| A-9 | The API server stays disabled when the key is shorter than 16 characters (handout statement; not confirmed in Hermes documentation) | Wrong key rule in the README | S1 | Behavior observed with a 15-character and a 16-character test key |
| A-10 | ChatGPT Edu sign-in works on the laptop and on the instance as two separate sign-ins; refresh tokens are single-use; a refreshed `auth.json` can be persisted and restored | Cloud primary dies after a restart | S8 ChatGPT OAuth persistence | Refreshed file snapshotted within 10 s; 3 of 3 restarts followed by a successful cloud turn; device sign-in confirmed possible for the owner's account |
| A-11 | Shared CPU: baseline of 6.25 percent per vCPU with a burst balance of at most 500 s | Throttled turns exceed the web UI timeout | S6 Cloud Run instance | 6-hour run of the M1 spike stack (defined in `TEST_PLAN.md` Section 2), repeated on the full deployed stack in M7: average CPU under 5 percent of one vCPU outside turns; cold start to healthy under 300 s; peak memory under 800 MiB |
| A-12 | The chosen region accepts instances; GCS and Secret Manager access work from an instance | Region or storage change | S6 | Instance created; describe output shows an Instance; bucket write and read; the bucket attached as a read-only Cloud Storage volume and visible as exactly 1 volume in the describe output; local-disk survival across stop and start recorded; secret read at run time |
| A-13 | Secrets can be read at run time through the API so a missing secret does not block the start | Missing secret stops the instance | S6 | Instance reaches healthy with one secret deliberately absent |
| A-14 | Userspace tailscaled with SOCKS5 reaches laptop Ollama through `tailscale serve` TCP 11434; a reusable non-ephemeral tagged key and persisted state keep the machine name; the grant restricts the port | No local route from the cloud | S5 Tailscale userspace SOCKS | 20 of 20 `/api/tags` calls succeed; 3 consecutive restarts keep the same machine name and a local turn succeeds after each; a non-granted port is refused; Ollama listens on loopback only |
| A-15 | gemma4:e4b at context 65536 fits the 16 GB laptop under recording conditions and is fast enough | Video cannot prove local inference | S4 Gemma latency | `ollama ps` shows CONTEXT 65536 and 100 percent GPU; cold full agent turn through the web UI of the M1 spike stack under 45 s; warm under 15 s (repeated through the deployed web UI in M8); 10 consecutive runs; no swap growth; with the recording, browser, and Telegram applications open. Any miss: switch to gemma4:e2b before any evidence is collected. Outcome (ADR 0020; `planning/evidence/m1-s4-gemma-latency-20261111.json`; direct Ollama calls, 1 run per case, not agent turns through the web UI): gemma4:e4b-mlx missed (103.1 s then 37.2 s on a 23809-token prompt, swap growth about 2.7 GB), so the switch rule applied and the local model is gemma4:e2b-mlx, served as `gemma4-a3:e2b-mlx` (26.4 s then 12.6 s, CONTEXT 65536, 100 percent GPU, swap growth about 0.25 GB). This gate is not passed for e2b: the web UI turns, the 10 runs, the recording conditions and the swap clause are still owed (ADR 0022) |
| A-16 | Thinking can be disabled for short local tasks and a long keep-alive holds the model | Slow local replies | S4 | Setting observed in the request and the reply; model still loaded after 30 idle minutes |
| A-17 | Local state change is detected within about 30 s | Video steps 6 to 9 route wrongly | S5 | Stop and start of Ollama each reflected within 35 s in 10 of 10 trials; otherwise shorten the probe interval within the CPU budget |
| A-18 | v0.22.7 supports adding a GitHub repository as a skill tap and installing from it | Advanced-integration evidence invalid | S9 skill tap install | Tap add, install, and run succeed in a clean container with an empty `HERMES_HOME`, starting with the version line |
| A-19 | Telegram long polling works from the instance with a numeric allowlist and one consumer per token | No messaging channel | S10 Telegram | Allowed user answered; other user ignored; zero conflict errors in 30 minutes |
| A-20 | An OAuth consent screen published In production (unverified, test account only) issues refresh tokens without the 7-day expiry; the broker can re-read a new token without a restart | Email and calendar fail during grading | S11 Google OAuth | Token minted under In production status; re-authorization picked up within 60 s without a restart; daily token-age report present. The 7-day survival cannot be observed in a spike and is tracked in the credential-expiry ledger |
| A-21 | Hermes cron is not exactly-once; our marker objects with `ifGenerationMatch=0` make delivery idempotent | Duplicate or missed deliveries | M5 test, not a spike | Kill after delivery and before snapshot, restore: zero duplicates in 10 trials |
| A-22 | Restart duration is short enough for the chosen cadence | Dead URL for graders | M7 measurement | 95th percentile restart duration recorded; feeds Section 3.8 |
| A-23 | Hermes cron at v0.22.7 supports an explicit timezone, delivers a job result to the owner's Telegram chat, ticks about every 60 s, can run a polling job with no model call, and a job can be run now through the scheduled delivery path on an instance with no terminal toolset | Briefing, recap, alerts or video steps 13 and 15 cannot be shown as scheduled deliveries | S12 Hermes cron and run-now (T-PRO-14, T-PRO-12) | 3 of 3 cron runs within 90 s of the configured local time, delivered to the allowlisted chat; configured tick interval at most 60 s and each measured gap at most 65 s (amended by ADR 0034 item T2 after a miss on "measured tick at most 60 s"); 0 model calls in 5 of 5 no-change polls; 3 of 3 run-now triggers produce the same delivery record with `trigger: run_now` and 0 chat turns |
| A-24 | The proxy can tell the source of a request (API server, Telegram, cron, auxiliary) and the plugin can record the platform of each session | The routing log `source` column and the cron-send block are wrong or missing | S13 request source (T-ROUTE-23) | 9 of 9 turns labelled with the correct source and 1 auxiliary call labelled `auxiliary`; platform recorded for 9 of 9 sessions |

Other risks:

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Restart rule conflict between the two handouts (ADR 0013, decided by ADR 0018) | Either lost reliability credit or a dead URL during grading; a grader may also read the planned restarts as an interruption or the pause as a change after submission | ADR 0018, no instructor answer awaited: three-hour restarts in the 48-hour window through an external switch, paused before the video and through grading; every restart logged with recovery evidence; the README explains the rule |
| Laptop sleeps or a VPN breaks Tailscale during the window or the video | Local route silently dies | Keep-awake command, lid open, powered; VPN off; local reachability logged after every start |
| Tailscale path stops after some hours while both sides look connected (reported in the reference) | Always-cloud routing | Health probe on real requests; restart tailscaled only, bounded |
| Web UI upstream timeout of 120 s | 502 on slow local turns | Latency gate A-15; pre-recording warm-up; trimmed tool list |
| Free-tier limits on NIM | Fallback fails under load | Cooldown, not blind retries; local as a further fallback |
| Google password change by a grader revokes Gmail tokens | Email and calendar fail | Re-authorization without restart; daily health check; README note |
| Token or key expires before regrades close | Feature dies during grading | Credential-expiry ledger with a check (Section 10) |
| Video exceeds 12 minutes | Listed failure mode | Timed dry run on the deployed build in M8 |
| Spend | Cost | Budget reported before each cloud action; owner-set budget alert; 1 vCPU, 1 GiB |

## 9. Owner prerequisites

Lead times are estimates. "Before" names the milestone that cannot start a live
step without the item.

| Item | Who acts | What the agent prepares | Lead time | Before |
| --- | --- | --- | --- | --- |
| NVIDIA developer account and API key | Owner | Secret name, model candidates, bounded test call | Minutes to hours | M1 (S7) |
| Tailscale account, agent tag, grant, reusable non-ephemeral tagged auth key. Done 2026-11-11 (`planning/prompts/2026-11-11T115352Z-approve-serve-and-spike-resources.md`; key used in `planning/evidence/m1-cloud-tailscale-spike-20261111.json`; the node tag itself was not recorded, ADR 0022) | Owner | Grant text, serve command, verification commands | 30 minutes | M1 (S5) |
| Temporary Gmail account and Google Calendar, 2-Step Verification off, synthetic content. Owner-reported as created 2026-11-11 (`prompts/2026-11-11T233135Z-gmail-account-and-telegram-bot-created.md`); not verified by any run | Owner | Checklist; synthetic data set | 30 minutes; phone verification at creation | M1 (S11) |
| Telegram bots: one production, one for local tests; numeric user ID. Owner-reported 2026-11-11 that a bot was created (same record); number of bots and the user ID not stated; not verified by any run | Owner | Allowlist configuration | 15 minutes | M1 (S10) |
| GCP project (or approval to reuse one) and the course credit. Done 2026-11-11 for the project (`planning/prompts/2026-11-11T114335Z-tailscale-and-gcp-ready.md`); the course credit is not recorded | Owner | Budget estimate, resource names, API list | 30 minutes | M1 (S6) |
| `gcloud` beta component. Done 2026-11-11 (`planning/prompts/2026-11-11T114335Z-tailscale-and-gcp-ready.md`) | Owner (local install) | Exact commands | 10 minutes | M1 (S6) |
| Google OAuth client and consent screen published In production | Owner | Scope list, redirect settings, step list | 30 minutes; mint the token as early as possible | M1 (S11) |
| ChatGPT Edu sign-in on the laptop and a separate one on the cloud instance. Laptop sign-in done 2026-11-11 (`planning/prompts/2026-11-11T114217Z-chatgpt-sign-in-done.md`; `planning/evidence/m1-chatgpt-relay-spike-20261111.json`); the cloud-instance sign-in is not done and is owed at M7 (ADR 0022) | Owner | Sign-in command sequence; snapshot check | 15 minutes each; device sign-in may be disabled by the workspace | M1 (S8), again at M7 |
| Public GitHub repository for the skill. Done 2026-11-11 (`planning/evidence/m3-skill-publication-20261111.json`) | Owner, explicit approval at that moment | Skill content, license, isolation and secret scan | 15 minutes | M3 |
| USC Zoom sign-in for the recording | Owner | Rehearsal checklist, timed dry run | 10 minutes | M10 |
| Billing budget alert covering the instance until regrades close | Owner | Suggested amount | 10 minutes | M7 |
| Instructor answer on the restart cadence. No longer needed: ADR 0018 (owner-confirmed) closed ADR 0013 and no answer is awaited | Owner asks | The question text (ADR 0013) | Unknown | No longer applies (was: before the freeze in M8) |
| Regrade close date | Owner | Used by the expiry check | Unknown | M8 |
| Decision on the attribution separator (ADR 0016). Done 2026-11-11 (`decisions/0025-attribution-separator-ascii-hyphen.md`) | Owner | The two options with their risks | Minutes | Decided: ASCII hyphen, no substitution statement; the existing line in `a3_assistant/search_tools.py` already has that form |
| Two devices on two networks never used with the test account, for the new-device sign-in test | Owner | Trial checklist (T-DEP-15) | 15 minutes | M1, again before upload |
| A dedicated Telegram user account for the recorded chat, or a recorded decision to use an existing one | Owner | Account inventory entry; grading risk statement | 15 minutes | M1 (S10) |
| Instructor answer on the video placement (conflict C8) | Owner asks | The question text | Unknown | Before the ZIP is built |
| Tavily account and API key for web search (ADR 0030; the owner may still change the backend) | Owner | Secret name `TAVILY_API_KEY`, one bounded test query, value-free check | Minutes (estimate); plan limits and key expiry to confirm at creation | M8 (T-SKILL-02); earlier for any live search check |

## 10. Credential-expiry ledger (template; no values)

The filled ledger records names and dates only, never a secret value, account
name, or address. A check fails when any expiry falls before the regrade close
date.

| Credential | Stored in | Created (UTC) | Expires or lifetime rule | Must exist before the window | Must not change after the window starts | Re-authorization without restart | Owner action to renew | Last health check (UTC) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ChatGPT sign-in state, cloud instance | Secret Manager and bucket snapshot | to fill | Refresh token single-use; lifetime not confirmed in M1; owed at M7 (ADR 0022) | yes | may refresh itself | not confirmed in M1; owed at M7 (ADR 0022) | Sign in again | to fill |
| ChatGPT sign-in state, laptop | Laptop only | to fill | Same | no | n/a | n/a | Sign in again | to fill |
| NVIDIA API key | Secret Manager | to fill | To confirm at creation | yes | yes | yes, read at call time | Create a new key | to fill |
| Tailscale auth key (reusable, non-ephemeral, tagged) | Secret Manager | to fill | At most 90 days | yes | yes | n/a; needed at every boot | Create a new key | to fill |
| Tailscale node key of the instance | Persisted node state | to fill | Key expiry disabled for tagged nodes, to confirm | yes | yes | n/a | Re-join | to fill |
| Google OAuth client secret | Secret Manager | to fill | No expiry | yes | yes | n/a | Recreate client | to fill |
| Google refresh token | Secret Manager, read by the broker at call time | to fill | No 7-day expiry under In production, to confirm; revoked by a password change | yes | may be re-issued | yes | Sign in and consent again | to fill |
| Telegram bot token, production | Secret Manager | to fill | No expiry unless revoked | yes | yes | no | Revoke and reissue | to fill |
| Telegram bot token, local tests | Local `.env` | to fill | Same | no | n/a | n/a | Revoke and reissue | to fill |
| API server key (grader access) | Secret Manager; Brightspace Comments | to fill | No expiry | yes | yes | no | Regenerate and resubmit | to fill |
| Test account passwords | Brightspace Comments only | to fill | Rotated after grading | yes | yes | n/a | Rotate after regrades close | to fill |
| Tavily API key (web search) | Secret Manager; local `.env` for development | to fill | To confirm at creation | yes | yes | to confirm in M7 (read from the environment at call time) | Create a new key | to fill |

The template has 12 rows (ADR 0024 added the Tavily key as the twelfth
credential). Storing that key in Secret Manager is a proposal that is still
open (ADR 0024 item O4). Until it is decided, T-SEC-10 keeps its count of 7
Secret Manager entries; if the proposal is accepted the count becomes 8 and
T-SEC-10 is amended with it.

## 11. Schedule facts

- Today is 2026-11-11. The assignment is due 2026-11-17; the owner stated
  Pacific Time (ADR 0026) and no time of day, so 23:59 Pacific
  (2026-11-18T07:59Z) is the working value. One grace day is available.
- A 48-hour window followed by export, the report, the video, the audit, and
  packaging means the window must start by about 2026-11-15. With the grace day
  the latest start moves by about one day.
- That leaves about four days for M0 to M8. This is a recorded risk, not a reason
  to cut scope, merge milestones, weaken a gate, or lighten evidence (ADR 0015).
  Progress is reported against milestones, unfinished checks are stated plainly,
  and when to submit is the owner's decision.
