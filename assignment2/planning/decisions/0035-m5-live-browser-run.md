# ADR 0035: The M5 Live Browser Run, Its Pre-Approved Rerun, and a Shared-MCP Turn

- Captured at (UTC): 2026-10-27T10:44:50.563197+00:00
- Status: decisions 1 to 3 accepted by explicit owner decisions, relayed by the
  coordinating session. Section "Run design" is this session's design, fixed before
  the run.
- Relevant milestone: M5. Checks T-UI-02, T-UI-03, T-UI-04, T-UI-07 (browser, real
  providers); supporting MCP-02.
- Source: [owner decisions](../prompts/2026-10-27T104450Z-m5-live-run-approval-and-extra-mcp-turn.md).

## Decision 1: one live browser run, reviewed in parallel (owner)

After the two non-ASCII characters are fixed (no spend), one paid live browser run
with the real providers and Tavily runs on that committed head, while the
coordinator's independent audit runs. Hard cap USD 0.60.

## Decision 2: one identical rerun is pre-approved (owner)

If the audit or the run forces a production code change, the same suite runs once
more on the final head, with the same cap and stop rules.

## Decision 3: one more turn for the shared MCP tool (owner)

An eighth turn asks for a summary of recent Python news, so that the Summary Agent
calls `tavily_search` as the Research Agent does in the web turn. The trace must show
it; if the supervisor routes elsewhere, the result is reported, not forced.

## Run design (agent design, fixed before the run)

Server: `uv run --frozen uvicorn main:app --env-file <assignment2/.env> --host
127.0.0.1 --port 8090` from this worktree, on a clean committed head, with
`ANTHROPIC_BASE_URL` and `ANTHROPIC_API_URL` removed from the process environment
(this agent's shell sets `ANTHROPIC_BASE_URL`, and `ChatAnthropic` would follow it;
without it the SDK uses its default endpoint). No key value is printed, logged,
recorded, or compared.

Turns, typed into the page in the built-in browser, in one session except turn 8:

| # | Query | Expected (the check records what happened) |
| --- | --- | --- |
| 1 | What does PEP 8 recommend for naming functions and variables? | Research Agent, `rag_retrieval`, chunk citations with chunk ID and PEP link |
| 2 | How many PEPs have the status Final? | Data Agent, `run_sql` |
| 3 | Summarize PEP 572. | Summary Agent, `get_document`, chunk citations |
| 4 | What is new in the latest Python release? | Research Agent, `mcp_tool_call` `tavily_search`, web citations |
| 5 | Summarize recent news coverage about the Python programming language from the past month. | Summary Agent `mcp_tool_call` `tavily_search` (decision 3) |
| 6 | Which PEPs introduced structural pattern matching, and what does the current Python documentation say about it? | corpus and web sources in one turn |
| 7 | Which of those PEPs was accepted first? | uses turn 6's context (in-process memory) |
| 8 | After Reset: What did I ask you just before this? | new session; no earlier question is revealed |

Pass criteria, per turn: the page receives `done` with status `completed` and no
`error` frame; the routing summary lists the agents with reasons and every LLM call
with provider, model, rule, and reason; the trace lists the steps in plain language
with raw JSON details; knowledge turns 1, 3, 4, 5, and 6 show at least one citation
with a working link (and a chunk ID for corpus sources); turns 1 to 7 each involve at
least two provider companies, except a turn that the supervisor answers directly.
For the run: at least two companies answer normal calls; no Tavily auth error;
turn 5's trace shows a Summary Agent `mcp_tool_call` (else reported); turn 8's answer
reveals no earlier question.

Cap enforcement: a page-side harness (`window.fetch` wrapper, not app code) reads
a copy of each response stream and sums `total_cost_usd` of the `llm_call` events.
Before each turn, if the spend so far plus USD 0.10 (above M4's largest turn, USD
0.093) would exceed USD 0.60, the run stops. Query embeddings cost below USD 0.001
for the whole run and Tavily credits are excluded, as in M4. A Tavily auth error or
a failed criterion stops the run.

## Consequences

- One paid run of up to USD 0.60; a second only if the code must change.
- Evidence: a reviewed report under `planning/evidence/` with each turn's agents,
  routes, citations, timings, spend, and Tavily calls; answer text is kept in short
  excerpts.
