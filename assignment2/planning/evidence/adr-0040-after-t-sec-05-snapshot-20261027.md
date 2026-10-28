# ADR 0040: M6 Plan Change for the M5 Page Findings, and the Dispositions of Every Carried Input

- Captured at (UTC): 2026-10-27T21:37:26.299844+00:00
- Status: Section 1 is accepted by explicit owner instruction (the M6 start
  instruction approves the plan change); the coordinator approved the listed plan-file
  edits. Section 2 is this session's definition of M6's planned modules. Section 3
  lists proposed changes outside those modules: **proposed, awaiting the
  coordinator's agreement**; logging them grants no permission to make them. Section 4
  gives every carried input a disposition; a disposition that depends on Section 3
  is marked "proposed". Section 5 lists decisions that belong to the owner.
- Relevant milestone: M6. Requirements DEP-05, DEP-06, DEP-07, ORCH-05, REL-01 to
  REL-04, SEC-01, SEC-03, MCP-07, and UI-02, UI-03, UI-04, UI-06, UI-08, UI-09 (page
  findings).
- Sources: [start M6](../prompts/2026-10-27T212524Z-start-m6.md); the owner's
  [merge decision](../prompts/2026-10-27T210828Z-m5-merge-approval-record.md); the
  carried findings
  [m6-inputs-from-m5-final-review-fe48b81.md](../evidence/m6-inputs-from-m5-final-review-fe48b81.md)
  (R1 to R29, C1, C2); the M4 inputs relayed in the start brief; ADR 0036 and ADR 0039
  consequences.
- Snapshots: `m6-*-before-adr0040-20261027.*` before the plan edits and
  `m6-*-after-adr0040-20261027.*` after them, under `planning/evidence/`.

## 1. Plan change (owner-approved)

- M6 takes the M5 page findings R13, R14, R15, R16, R25, R26, R28, R29, and R27 (the
  `/index.html` route; disputed, but cheap and grader-facing).
- `MILESTONES.md` M6: requirements add UI-02, UI-03, UI-04, UI-06, UI-08, UI-09; the
  deliverables add the page fixes and a disposition for every carried input; the exit
  checks add T-UI-01 (the route) and T-UI-02, T-UI-03, T-UI-04, T-UI-07, rerun after
  the fixes in the built-in browser over labeled doubles and in the page part of the
  live run.
- `TEST_PLAN.md`: T-UI-01, T-UI-02, T-UI-03, T-UI-04, and T-UI-07 are scheduled in M5
  and M6. T-UI-01's pass criterion adds that `/index.html` opens the page; T-UI-07's
  adds that answers render their Markdown without raw markup and that no wrong
  notice is shown after Stop.
- R23 carve-out in T-MCP-04 (owner decision ADR 0036, disputed row 31): keys are not
  probed at startup, so with a bad Tavily key the app starts and `/health` stays ok
  until the first `tools/call` fails; from then on `/health` reports Tavily degraded,
  and the turn answers with a notice. The M5 clause "health degraded with HTTP 200"
  applies to an unreachable or failing Tavily, and to a bad key after the first call.
- `REQUIREMENTS.md`: the UI rows whose checks M6 reruns (UI-02, UI-03, UI-04, UI-06,
  UI-08, UI-09) add M6 to their milestone column. No requirement text changes.
- `milestones.json` M6 gains two acceptance lines: the page findings are fixed with
  regression tests and the T-UI checks pass again; every carried input has a recorded
  disposition.

## 2. M6's planned modules

Changes in these paths are within M6's planned scope:

- `src/state/` (the durable store, its guard, history bound, TTL field), and
  `scripts/verify_firestore_saver.py` (its emulator gate);
- `src/api/runtime.py` (which saver is wired, and the degrade path's runtime side)
  and the conversation-memory part of `src/api/health.py`;
- `static/` and the `/index.html` route in `src/api/app.py` (Section 1);
- tests (`tests/`, including `tests/app/conftest.py`), fault-matrix tooling, the
  freeze record, and the held-out suite under `evaluation/`;
- documentation that describes these, and correction records.

Everything else is an existing module of M1 to M5; changing its behavior needs the
coordinator's agreement first (Section 3).

## 3. Proposed changes outside M6's planned modules (awaiting the coordinator)

| # | File (milestone) | Proposed change | Items |
| --- | --- | --- | --- |
| P1 | `src/graph/runner.py` (M4) | Real degrade path. The turn first reads the session's state (bounded by a setting, default 8 s; today a fixed 2 s). If the read fails or times out, the turn runs on a graph without a checkpointer: it answers without earlier turns, writes nothing, and `state_load` reports `unavailable` with the error kind; the answer's Notes say memory was not used. If the read succeeds, the durable graph runs with `durability="exit"` (one checkpoint write per turn, at its end). `state_save` reports the guard's write outcome (`ok`, `failed`, `skipped`) instead of inferring it from a read-back, and a stopped or cancelled turn is not saved. After a saved turn, older checkpoints of the session are pruned (bounded, best effort). | R4, R5, R6, ADR 0039 (degrade path; cancel overlap), ADR 0009 (history bound) |
| P2 | `src/graph/state.py` (M4) | The `messages` reducer keeps only the newest 40 messages and at most about 400,000 characters, so one stored channel value stays far below Firestore's 1 MiB document cap. The models still see the last 6 (unchanged). | ADR 0009, ADR 0036 consequence |
| P3 | `src/telemetry/redaction.py` (M4) | R1's suggested fix: end the fallback URL at the first character that NFKC-normalizes to `/?#@:`, give the rest back unchanged, append `/[redacted]` only when something was removed; idempotence tests. | R1 |
| P4 | `src/graph/finalize.py` (M4) and `src/agents/sources.py` (M4) | Stream pieces after one scrub, with no second redaction (R2); docstring (R3); hold back a tail as long as the longest configured secret, so a credential split across two model chunks is scrubbed whole (C1); linear handling of long whitespace runs in the marker stream filter; the same whitespace rule (Unicode) after an unclosed final marker in the stream filter and in `check_markers`. | R2, R3, C1, M4 items |
| P5 | `src/agents/agent.py` (M4) | After awaiting a child (tool call, model call), re-raise the task's own pending cancellation, so Stop is never absorbed; a stateful-MCP disconnect test asserts that no model call starts after the client leaves. | R7, ADR 0039 (cancel overlap) |
| P6 | `src/mcp/tavily.py` (M4) | Bound the closing DELETE of a stateful MCP session by the attempt timeout. | M4 item |
| P7 | `src/rag/store.py` (M2) | R10: `mkdtemp` inside the `try`, the failure remembered as `IndexUnavailable` with its errno name. R8: copy without the source's directory modes (own walk with `copyfile`), report the errno of the first failed entry, and remove the holder even after a partial copy; a real read-only source under `RLIMIT_FSIZE` in the test. | R8, R10 |
| P8 | `src/api/app.py` warm-up (M5) and `src/agents/tools.py` (M4) | R9: the warm-up also reads the last stored vector; a corpus-search failure stays reported until several consecutive searches succeed (the count of recent failures is shown). R11: a blank search query is rejected at the tool boundary and does not touch `last_query_error`. | R9, R11 |
| P9 | `src/rag/citations.py` (M2) | Linear marker patterns (the ADR 0031 shape), with a timed hostile-input test. | M4 item |
| P10 | `src/agents/tools.py` (M4) | Text that cannot be encoded (lone surrogates) in tool output is replaced before it reaches a provider, so it cannot count against a provider's circuit. | ADR 0039 (M3 classification) |
| P11 | `src/agents/prompts.py` and `src/agents/agent.py` (M4) | Each tool round tells the agent which round it is and how many remain, so it can stop searching in time; the limits themselves (3 rounds, 4 calls) are unchanged. | M4 item (round limit) |
| P12 | `src/graph/live_check.py` (M4 tool, not production) | Copy the `attempts` and `waited_seconds` fields of tool events into live reports. | M4 completion record item |
| P13 | `src/graph/health.py` (M4) | Found by the M6 fault matrix (added 2026-10-27T22:20Z): with the index directory unreadable, `Path.is_file()` raises `PermissionError` (Python 3.13), so `/health` replaces every dependency entry with one `dependencies` entry. Treat an unreadable index path as absent and report the error kind, so every component is still reported. | Fault matrix cells `index-unreadable-dir` (strict xfails) |
| P15 | `src/graph/finalize.py` (M4) | Found by the M6 T-SEC-05 test (added 2026-10-27T22:40Z): the streamed pieces are scrubbed, but the final answer stored in state (and so in the checkpointed conversation and the next turn's history) is not, so a configured key that a model echoed would be stored. Scrub the stored answer with the same redactor. Reaching it needs a key in a model's context, which the design never provides. | `test_m6_untrusted.py` (strict xfail); SEC-01 |
| P14 | `src/graph/health.py` (M4) | Found by the M6 fault matrix: with one provider's circuit open, `providers` stays `ok` (degraded only below two usable providers), so `/health` reads ok while a fallback is in use. Report `providers` degraded while any configured provider's circuit is open or a key is missing, naming the providers. Grading risk either way: a grader may expect "degraded" when a provider is down; the change makes `/health` degraded in a local run with a missing key. | Fault matrix (provider rows); REL-01 "correct degraded health" |

Each change gets a test that fails on the `d528e58` code, a rerun of the reviewers'
probe where one exists, and a recorded regression power. The held-out freeze waits
for these decisions.

## 4. Dispositions

| Item | Disposition |
| --- | --- |
| R1 | Proposed fix P3 (with tests). |
| R2, R3 | Proposed fix P4. |
| R4, R5, R6 | Proposed fix P1; the guard's bounded writes (Section 2, `src/state/`) also fix R6's hang. |
| R7 | Proposed fix P5. |
| R8, R10 | Proposed fix P7 in M6: a read-only filesystem is the Assignment 1 deduction case, so it is not left for M7. |
| R9, R11 | Proposed fix P8. |
| R12 | Fixed in M6 docs (`docs/sections/api-and-frontend.md`). |
| R13, R14, R15, R16, R25, R26, R28, R29 | Fixed in M6 (Section 1), with regression tests and the reviewers' render probes. |
| R27 | Fixed in M6 (Section 1): `GET`/`HEAD /index.html` redirects to the page, in any letter case. |
| R17, R18 | Fixed by a superseding correction record in M6 (hashed evidence is never edited). |
| R19, R20 | Done: the coordinator applied both when posting the PR #30 comment (comment 6453719710 names them). No repository change. |
| R21 | Deferred to M10: no effect on today's scans (the Assignment 2 history scan uses `-- assignment2`), and a scanner-configuration change needs its own reviewed record; M10 re-audits the scanner configuration with the Assignment 1 baseline item (ADR 0038). |
| R22 | Deferred to M10: the open item it words is M10's; the posted PR #30 comment already states the Assignment 1 workflow triggers in full. |
| R23 | Fixed in M6 by the TEST_PLAN carve-out (Section 1). No code change (owner decision ADR 0036 row 31). |
| R24 | Owner decision (Section 5). |
| C1 | Proposed fix P4, plus the doc sentence scoped to what the code does. |
| C2 | Fixed in M6 tests: the guard also refuses `gethostbyname`, `gethostbyname_ex`, and UDP `sendto`/`sendmsg` to non-loopback targets. |
| TTFT (M4, live median about 22.6 s) | Tied to R24 (Section 5); measured again in the held-out run, reported in M9. |
| Research Agent round limit (M4; M5 runs 2 and 3, turn 4) | Proposed P11; the limits stay (owner decision ADR 0025). |
| `src/rag/citations.py:24` pattern shape (M4) | Proposed fix P9. |
| Non-ASCII whitespace after an unclosed final marker (M4) | Proposed fix P4. |
| Closing DELETE not bounded (M4) | Proposed fix P6. |
| Quadratic stream filter on long whitespace (M4) | Proposed fix P4. |
| Wording nits in M4 offline checks v3 (M4) | Fixed by a superseding correction record in M6. |
| Degrade path when the store cannot be read (ADR 0039) | Proposed fix P1; the guard and runtime parts are in Section 2. |
| Unencodable text reaching a provider from tool output (ADR 0039) | Proposed fix P10. |
| Cancel slower than 5 s overlapping a new same-session turn (ADR 0039) | Proposed fixes P5 (cancellation not absorbed), P6 (bounded DELETE), and P1 (a stopped turn writes no state, so an overlap cannot replace the newer turn's memory). |
| Live report lacks `attempts` and `waited_seconds` (M4 completion record) | Proposed fix P12. |
| In-flight streams at SIGTERM (ADR 0036 consequence) | M6 measures and records the shutdown phase in the fault matrix; the uvicorn graceful-shutdown timeout is set in M7 (ADR 0039 consequence). |
| Index copy memory and graceful shutdown on Cloud Run (ADR 0039 consequences) | M7 and M8, as ADR 0039 assigns. |

## 5. Owner decisions (not decided here)

- **R24 and T-UI-06.** How to define "several token frames" and "well before `done`",
  and whether to show visible progress before the final answer streams. Options,
  risks, and a recommendation go to the coordinator in a separate note.
- **AGENTS.md loop-guard sentence (ADR 0025).** Asked of the owner directly in this
  session; until answered, AGENTS.md and REL-03 still differ on loop guards.
- **Paid runs.** The held-out run, the GT tasks, the live T-MCP-04 cases, and the page
  part of the live run need the owner's approval of a budget first.
- **A bounded live Firestore check.** Recommended to stay in M8 (T-LIVE-07); enabling
  the Firestore API is a cloud action that needs the owner's approval at the time.

## Consequences

- Plan files change only between the before and after snapshots.
- Until the coordinator agrees to Section 3, the items it covers stay open, and the
  freeze record and the held-out suite wait, because a later fix would turn the suite
  into regression evidence.
