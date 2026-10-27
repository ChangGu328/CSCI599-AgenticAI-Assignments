# ADR 0039: M5 Delta-Review Fixes, Corrections to ADR 0036, and the Run Preconditions

- Captured at (UTC): 2026-10-27T19:10:20.532729+00:00
- Status: agent decisions under the owner's standing policy (full marks over
  deadline) and the coordinator's request to fix the delta review of `1e604de`
  (findings D1 to D42). Section "Run preconditions" records owner decisions already
  captured in prompt records.
- Relevant milestone: M5. Requirements UI-03, UI-05, UI-09, REL-01, REL-02, SEC-01.
- Source: the coordinator's delta review (93 agents, two verifiers per finding, no
  keys or paid calls), relayed 2026-10-27 at about 18:56Z; prompts
  `2026-10-27T170152Z-m5-fix-audit-then-full-rerun.md` and
  `2026-10-27T173702Z-m5-final-run-lid-closed-displays-on.md`.
- Supersedes, in part: [ADR 0036](0036-m5-audit-fixes.md) (see "Corrections to
  ADR 0036") and the D17-related part of its decision H.

## Changes outside M5's planned files

| File (milestone) | Change | Finding |
| --- | --- | --- |
| `src/telemetry/redaction.py` (M4) | `Redactor.scrub` (no length cap); a URL that `urlsplit` rejects keeps only its scheme and host text, so `Redactor.text` never raises | D16, D23, D25 |
| `src/graph/finalize.py` (M4) | Scrub a whole text before cutting it into token pieces | D16, D23 |
| `src/graph/runner.py` (M4) | State read-backs bounded to 2 s; `state_save` reports `unchanged` when the checkpoint did not change | D10, D12 |
| `src/agents/tools.py`, `src/graph/health.py` (M4) | `last_query_error` records the latest failed corpus search; `/health` marks the index degraded until a search succeeds | D15, D19 |
| `docs/sections/orchestration.md` (M4) | `state_save` statuses | D12 |
| `tests/app/test_graph_health.py` (M4) | The exact `vector_index` entry gains `last_query_error: None` (an added key, no assertion removed) | D15 |
| `src/config.py` (M1) | `redact_url` returns `(invalid URL)` for a URL `urlsplit` rejects; `TAVILY_MCP_URL` must parse as an http(s) URL with a valid port, else it is rejected (default used, reported under configuration) | D20, D26 |
| `src/rag/store.py` (M2) | A read-only copy is made at most once: a failed copy is removed at once and its failure (with the errno name) remembered; a copy is removed at exit and at app shutdown | D13, D14, D27 |
| `tests/app/conftest.py` (new, all application tests) | The network guard: refuses DNS lookups of non-loopback names (IP-aware) and connects to non-loopback addresses, for every test module | D34 |

## M5 changes

- **Gate (D2, D3, D4).** `SessionGate.enter` returns a per-request token and `leave`
  releases only that request's entry. The cancel wait uses `asyncio.wait` with a
  hard 5-second bound (no forwarded or repeated cancellation). After its own Stop,
  the page retries a 409 for up to 6 seconds. A new test records the gate while a
  cancelled call cleans up; it fails for a "cancel without waiting" mutant. The page
  retry (D3) has no automated test; the browser recheck below exercises it.
- **State events (D11, D12).** The page states only what was read ("could not be
  read"), and reports the after-turn read-back as what memory holds. With a store
  whose reads fail, the turn fails with `turn_failed` (LangGraph reads the checkpoint
  too); a real degrade path (answer without memory) is M6. The ADR 0036 test that
  claimed otherwise now asserts the actual outcome.
- **Honest fallback (D17).** `no_agent_result` (some call answered, no agent result)
  joins `providers_unavailable`; both send `error` before `done` with status `error`.
- **Renderer (D5 to D9, D18, D32, D33).** Bounded, non-overlapping patterns (linear on
  hostile lines; timed test); bold may hold code spans and single-star italics;
  `***x***`; links and bare URLs allow one level of balanced parentheses; trailing
  punctuation found by a backward scan; link text never holds a link; a fence inside
  a list item stays in the item; lists may start at 0; the page counts code points.
- **Warm-up (D15, D19).** After the count check, one nearest-neighbour query with a
  stored vector.
- **Configuration and health (D21).** Every configuration problem is reported
  together (`env_file_unreadable` with `rejected`, credentials kept).
- **Static (D22).** `/static/index.html` redirects in any letter case.
- **Logs (D24).** Every non-numeric log argument becomes redacted text.
- **Entry point (D35, D40, adopted though disputed).** `python main.py` binds `HOST` if
  set, else `0.0.0.0` only on Cloud Run (`K_SERVICE`), else `127.0.0.1`, with a
  notice when binding `0.0.0.0`; an empty `PORT` counts as unset.
- **Wording (D31, D41, adopted though disputed).** The docs no longer say "never
  overlaps" or "exactly one": the turn is given up to 5 seconds to stop, then the
  session is released anyway.
- **README (D30).** The local-run section shows how to build and check the index,
  with the paid step marked.
- **Browser recheck (D29).** The v2 offline report's claim of a browser recheck
  after the ADR 0036 fixes has no evidence record, so it stands unproven. A post-fix
  recheck over labeled doubles is recorded as its own evidence file, in the shape of
  `m5-browser-doubles-20261027.json`, before the live rerun.
- **D1** (the Gitleaks gate) was fixed by ADR 0037 and ADR 0038.
- **D42** was refuted by the verifiers; no change.

## Corrections to ADR 0036 (D28, D36, D37)

- It said one M5 test changed its expected frame sequence. In fact, besides that
  test (`test_a_graph_failure_becomes_an_error_frame_then_done`), the contract test
  (`test_a_turn_streams_the_five_frame_types_in_contract_order`) relaxed its
  assertion from "no frame has a `messages` key" to "no frame's `messages` is a list"
  (state events carry a message count) and gained assertions on the two state
  events; `test_a_build_without_the_page_still_serves_the_api` gained
  `warm_up=False` (finding I); the test doubles' first-output and call timeouts
  changed from 10/30 s to 30/60 s.
- "Amends ADR 0034 decision 4" should read "amends ADR 0034 Section 2" (the
  disconnect statement).
- "Every M5 test module now enables a guard" should read "every M5 test module that
  runs the app"; `test_page_render.py` did not. Since this ADR, the guard applies to
  every application test through `conftest.py`.

## Record names (D38)

`m5-offline-checks-v1-20261027.json` reports the recorder labels `m5-*-v1`;
`m5-offline-checks-v2-20261027.json` reports the labels `m5-*-v3`; the labels
`m5-*-v2` (at e5dfea5 and later) have events only and no summary report.

## Run preconditions (D39)

- 2026-10-27T16:58:35Z (owner, prompt `2026-10-27T170152Z-...`): no spend until the
  audit fixes pass; then the full 8-turn run of ADR 0035; the lid must read open,
  `caffeinate -dimsu` must run.
- 2026-10-27T17:35:08Z (owner, prompt `2026-10-27T173702Z-...`): the lid rule is
  replaced by AC power, `AppleClamshellCausesSleep = No`, and an external display
  online, checked with the sleep log before every turn; one more identical run is
  pre-approved if production code changes.
- This ADR's code changes are production changes, so that pre-approved run applies
  to the final head.

## Consequences and later inputs

- M6: a real degrade path when the store cannot be read (answer without memory);
  M3's classification of unencodable text reaching a provider from tool output; a
  cancelled call that takes more than 5 seconds to stop can overlap a new
  same-session turn.
- M7 and M8: on Cloud Run `/tmp` is memory, so a read-only index copy costs about
  254 MiB of instance memory; make the index writable by the runtime user (`COPY
  --chown`) so the copy is a fallback only. Start uvicorn with a graceful-shutdown
  timeout below Cloud Run's SIGTERM grace period, so an open stream cannot keep the
  lifespan cleanup (which removes the copy) from running.
