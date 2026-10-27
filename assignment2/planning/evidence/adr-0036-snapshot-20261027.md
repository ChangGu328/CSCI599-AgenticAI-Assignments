# ADR 0036: M5 Audit Fixes, Including Small Changes to M1, M2, and M4 Code

- Captured at (UTC): 2026-10-27T17:20:03.559646+00:00
- Status: agent decisions within the owner's instruction to fix the coordinator's
  audit findings before the final live run. Decisions on disputed items are this
  session's, recorded for the coordinator.
- Relevant milestone: M5. Requirements UI-03, UI-05, UI-09, REL-01, REL-02, SEC-01;
  supporting RAG-04.
- Source: [owner decision](../prompts/2026-10-27T170152Z-m5-fix-audit-then-full-rerun.md)
  and the coordinator's audit of M5 head `92fb7f5` (six dimensions, two verifiers
  per finding, no keys or paid calls). Finding numbers below are the audit's.
- Amends: [ADR 0034](0034-m5-sse-api-and-chat-page.md) decision 4 (a disconnect
  now cancels the turn once, and the session is released after it stops) and its
  consequence on conversation memory (now bounded).

## Changes outside M5's planned files

| File (milestone) | Change | Finding |
| --- | --- | --- |
| `src/graph/runner.py` (M4) | Emit `state_load` after `turn_start` and `state_save` before `turn_end`: checkpointer, durable, status (`ok`, `empty`, `none`, `unavailable`), message count, short checkpoint ID. A failing state read is reported and never fails the turn. | 7, 23, 26 |
| `src/telemetry/trace.py` (M4) | Add the two types to `TraceType`. | 7 |
| `docs/sections/orchestration.md` (M4) | Two rows in the trace-event table (the drift test compares it with `TRACE_TYPES`). | 7 |
| `src/graph/finalize.py` (M4) | `_stream_text` streams text over 4,000 characters in pieces split at whitespace, so the redactor's 20,000-character string cap never cuts a fallback answer or a Notes section. | 17 |
| `src/rag/store.py` (M2) | If the index directory or any of its files is not writable, open a one-time copy in a private temporary directory (also after a "readonly" error); `read_only_copy()` reports it, and an unrecoverable case names the read-only cause. | 3 |
| `src/config.py` (M1) | `redact_url` keeps a malformed port as written instead of raising. | 12 |

All existing M1 to M4 tests pass unchanged, except one M5 test whose expected frame
sequence now includes the two state events.

## M5 changes

- **A (2, 5, 6) Disconnect.** `event_stream` cancels its producer once, inside a
  shielded scope, and waits up to 5 seconds for it, so LangGraph cancels its running
  node tasks; the session is released only after that. A regression test over a
  real uvicorn socket checks that the silent final-answer call is cancelled before
  the session frees, and that a same-session request does not overlap it.
- **B (4, 19, 21) Markdown.** The page renders italics (`*x*`, `_x_`), links
  (`[text](https://...)`, through the same URL check), markers inside bold, nested
  bullets, and numbered lists that keep their numbers across blank lines and
  sub-items (`start` when a list begins above 1). A bare URL keeps sentence
  punctuation outside its link. Still no HTML parsing of any text.
- **C (7, 23, 26) State events** are rendered as "Memory load" and "Memory save"
  rows, a "conversation memory" filter, and a memory line in each turn's routing
  summary.
- **D (3)** as above; `/health` shows `read_only_copy` and why. M7 should still
  make the index owned by the runtime user, because the copy costs disk (memory on
  Cloud Run) and start time.
- **E (15)** A query that cannot be encoded as UTF-8 (a lone surrogate) gets 422, so
  no provider sees it and no circuit counts it. M3's classification of such
  provider errors is unchanged (M6 input).
- **F (17)** as above.
- **G (36)** `HEAD /` and `HEAD /health` answer 200.
- **H (37)** When no provider answered any call of the turn, the stream sends an
  `error` frame (`providers_unavailable`) before `done`, and `done.status` is
  `error`; the page shows the error. A fallback after other calls succeeded stays a
  completed, partial answer.
- **I (27)** The test that reached `fake-tavily.test` runs without the warm-up, and
  every M5 test module now enables a guard that refuses non-loopback DNS lookups.
- **Minor:** `/health` replaces non-finite floats with null and serializes inside
  its own fallback (8); the warm-up checks the index's chunk count against the build
  manifest and reads the metadata database once, and a failed check degrades that
  component (9); `python main.py` treats an empty or invalid `PORT` as 8080 and binds
  `0.0.0.0` when `PORT` is set (10); an unreadable `.env` is skipped and environment
  credentials still apply, reported under configuration (11); session and chunk IDs
  use `fullmatch` and ASCII digits (13, 24); the log filter keeps uvicorn's access-log
  arguments as a tuple (14); the page trims lines in linear time (16); a non-JSON body
  gets "Send the body as JSON with the header Content-Type: application/json." (18);
  a web citation without an absolute http(s) URL shows "(URL unavailable)" (20);
  `/static/index.html` redirects to `/` (22); conversation memory keeps at most 500
  conversations, least recently used dropped first, with counts in `/health` (25);
  the OpenAPI entry for `/api/chat` describes the event stream and the 409 (critic).
  Finding 29 (the `pyproject.toml` mypy line) is already recorded in ADR 0034
  Section 1.

## Disputed items

| Item | Decision |
| --- | --- |
| 30 NaN or Infinity in frames | Fixed: non-finite floats become null in every frame; encoding uses `allow_nan=False`. |
| 31 `/health` ok with invalid keys | Not changed. Keys are not probed at startup by design (no network call that can stop or slow startup, and no spend). A bad provider key shows after the first failing calls (circuit), and a bad Tavily key at the first `tools/call` (unavailable at once, ADR 0026). This is the T-MCP-04 split of ADR 0029: the bad-key clause is checked in a graph turn (M4), not in `/health` alone. |
| 32 Missing static directory | Fixed: `/static/*` answers 404 and `/health` has a `frontend` component. |
| 33 CRLF split across chunks, CR-only | Fixed in the page's reader; covered by a Node test. |
| 34 T-SEC-03 never checks `done` | Fixed by a test that feeds the key into `turn_end` summary fields. |
| 35 Encode-failure fallback untested | Fixed by a test for a failing trace frame and a failing `done` frame. |

## Consequences

- Production code changed, so the pre-approved full 8-turn live run (ADR 0035
  decision 2) runs on the final head.
- M6 inputs: in-flight streams at SIGTERM; per-conversation checkpoint history still
  grows with every turn (bounded only by the conversation cap); M3's handling of
  unencodable text that reaches a provider from tool output; time to first token.
- M7 input: make the index directory writable by the runtime user (for example
  `COPY --chown`), so the read-only copy is a fallback, not the normal path.
