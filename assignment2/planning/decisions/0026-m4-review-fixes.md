# ADR 0026: M4 Fixes for the Live Failures and the Coordinator's Review

- Captured at (UTC): 2026-10-27T03:00:33.341080+00:00
- Status: agent decisions implementing the owner-approved fixes (ADR 0025 and the
  prompt it cites). The owner or the coordinator may amend them.
- Relevant milestone: M4. Requirements ORCH-05, ORCH-09, MCP-07, REL-01, SEC-01,
  SEC-03, RAG-04, RAG-10; checks T-ORCH-02, T-ORCH-05, T-ORCH-07, T-MCP-04,
  T-SEC-03, T-RAG-08, T-DOC-02.
- Sources: [owner decisions and review findings](../prompts/2026-10-27T024308Z-m4-live-follow-ups-and-review-fixes.md);
  live evidence `../evidence/m4-live-20261027T021252Z.json` and
  `../evidence/m4-live-badkey-diagnosis-20261027.json`.
- Supersedes, in part: [ADR 0023](0023-m4-supervisor-agents-and-shared-mcp.md)
  Section 6 items 2 and 3 (the Tavily failure model) and Section 3 item 2 (tool
  execution). The rest of ADR 0023 stands.
- Partly superseded by:
  - [ADR 0028](0028-m4-spend-guard-and-split-live-evidence.md), row R9: the spend
    pre-check uses each turn's own estimate;
  - [ADR 0030](0030-m4-bounded-tavily-429-retry.md), the Tavily failure model: an
    HTTP 429 is retried once before it counts as a failure;
  - [ADR 0031](0031-m4-linear-marker-regex-and-delta-audit-fixes.md), finding C1:
    the marker patterns are rewritten in linear form and match what they matched
    before.

## Fixes

| Finding | Change |
| --- | --- |
| F1, R2 | Tavily: a JSON error object with an HTTP status inside a successful tool result is a failure. Auth (401, 403) makes Tavily unavailable at once and no request is sent within the retry delay. Transient failures (5xx, 429, timeout, connection, session, tool error) mark it degraded; three in a row (`TRANSIENT_FAILURE_THRESHOLD`) open a breaker for the retry delay; a success clears it. Health reports `unchecked` before first use. |
| F2 | Data Agent prompt: answer only what the query results answer; never explain PEP content from memory. Supervisor rule: a Data Agent result never covers what a PEP says; give each agent only its part. Finalize rule: drop explanations of a PEP or page that carry no marker. |
| R1 | One Chroma collection per index directory per process (`src/rag/shared_collection.py`), opened once behind a lock with a double-checked cache, shared by document reads and retrieval; the retriever opens off the event loop. Reproduced before the fix (four concurrent reads failed in a fresh process) and tested in fresh subprocesses after it. |
| R3 | `run_sql` and `list_documents` put the counts and any truncation notice first, fit the rows to 4,500 characters, and say "N of M rows shown"; tool arguments in the log are cut at 600 characters. |
| R4 | History shown to any prompt has no `[S#]`/`[W#]` markers and no Notes section; the round template says earlier markers do not apply. |
| R5 | `LLMExecutor` bounds each non-streaming attempt by `LLM_ATTEMPT_TIMEOUT_SECONDS` (45 s); settings validation requires three attempts to fit into the agents' window. Approved by ADR 0025 decision 2. |
| R6 | An attempt cut short by the turn deadline is classified `deadline` (not in the circuit kinds). One M3 test asserted the old `timeout` classification for exactly this case; it now asserts `deadline` and that the provider's failure count stays 0. Every other M3 test is unchanged and passes. |
| R7 | Each tool call is bounded (60 s, less near the agent's deadline); calls run concurrently and are recorded in call order as each finishes; a timeout or exception becomes a tool error, not an agent failure. |
| R8 | Live query set v2 (`evaluation/m4/dev_live_queries_v2.json`) with exact agent sets, required tools, cited PEP prefixes, content keys, and a suite check that different classes take different first routes (T-ORCH-04 live). v1 and its result are unchanged. |
| R9 | The live run checks, before each turn, the spend so far plus the larger of the turn's estimate and the costliest turn so far; a turn whose running cost would pass the cap is stopped; embedding cost accrues per turn. |
| R10 | The T-ORCH-02 data-route test asserts END: `turn_end` completed, the streamed answer, `answer_status`, and the finalize route. |
| R11 | Tests push the sentinel and a key-bearing URL through a real `Tracer` (payload and stream item), a stubbed live report, and call-time auth, 5xx, 429, and hang paths. |
| R12 | Live scoring and the turn summary count providers and companies only from successful attempts; tools used by an agent are merged across its runs. |
| C1 | Markers are matched case-insensitively with ranges and other separators (`[S1-S9]`, `[S1-3]`, en dash, `[S1 S9]`, `[S1 and S9]`); ranges up to 50 are expanded, valid markers kept, invalid ones removed and traced. If the final answer drops every marker the agents cited, a `Sources:` line lists them, the status is `partial`, and a Note says so. |
| Loop guards (ADR 0025) | Calls not run emit `tool_call` with status `not_run` and the reason; a forced final round adds a notice and a Note. |
| Lower priority | The log redaction filter is installed when the graph's dependencies are built; web closing tags are escaped case-insensitively, web titles and URLs in the finalize prompt sit inside an untrusted `<sources>` block, and only http and https URLs can become citations; credential query parameters are matched by exact name, so `author=` and `keyword=` survive; a repeated delegation finishes the turn (`duplicate_guard`); health reports a failed index open; a missing metadata database during `get_document` is disclosed; the "PEP N does not exist" notice is no longer suppressed; the documented `next_agent` type matches the code and T-DOC-02 now checks types. |

## Evidence hygiene

- `../evidence/m4-offline-checks-20261027.json` (at `873a964`) is superseded by the
  offline evidence recorded at the final head; it stays unchanged.
- The start prompt record's "faithful English translation" label is corrected by
  the note in the 2026-10-27T024308Z prompt record; hashed records are not edited.

## Alternatives considered

- **Disable the per-round call limit instead of tracing it.** Rejected by the
  owner (ADR 0025): keep the guard, make it visible.
- **Retry Tavily on every call after an auth failure.** It would send the bad key
  on every turn; the retry delay already re-checks.
- **One lock around all Chroma calls.** Unnecessary: only the first open races; the
  shared collection object is safe to read concurrently after that.

## Consequences

- The live rerun (ADR 0025 decision 4) uses query set v2 and the hardened spend
  guard.
- AGENTS.md still carries the old sentence on bounds until the owner confirms the
  wording in ADR 0025.
