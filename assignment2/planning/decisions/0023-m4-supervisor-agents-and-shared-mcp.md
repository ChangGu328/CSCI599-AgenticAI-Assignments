# ADR 0023: M4 Supervisor Graph, Agents, Shared MCP Tools, and Trace

- Captured at (UTC): 2026-10-27T01:55:45.902652+00:00. The event that records it links an
  immutable snapshot.
- Status: agent decisions within the authorized M4 scope. The owner or the
  coordinator may amend them. Section 9 lists one proposal that needs the
  coordinator's approval before it changes any plan file.
- Partly superseded by [ADR 0024](0024-m4-live-run-and-final-answer-citation-requirement.md):
  the owner adopted the Section 9 proposal as RAG-10 and T-RAG-08 under M4.
- Partly superseded by [ADR 0025](0025-m4-loop-guards-latency-sse-and-rerun.md)
  (Section 3 item 4, loop guards, and the latency risk), by
  [ADR 0026](0026-m4-review-fixes.md) (Section 6 items 2 and 3, and Section 3
  item 2), and by [ADR 0029](0029-m4-audit-fixes-t-mcp-04-split-and-replacement-live-run.md)
  (Section 6, as far as it implies that M4 proves T-MCP-04 in full).
- Relevant milestone: M4. Requirements ORCH-01 to ORCH-09, MCP-01, MCP-02,
  MCP-06, MCP-07, REL-01, SEC-03; supporting RAG-04, ROUTE-02.
- Source: [start M4](../prompts/2026-10-27T011749Z-start-m4.md).
- Inputs: the handout, the `assignment2/` tree at `origin/main` `9836f7c`, and
  the installed sources of the pinned libraries: `langgraph` 1.2.17,
  `langchain-core` 1.7.0, `langchain-mcp-adapters` 0.3.2, `mcp` 1.30.0, `httpx`
  0.28.1, `langchain-openai` 1.7.2, `langchain-anthropic` 1.7.6,
  `langchain-google-genai` 4.4.2 (clean room: no other branch or PR was read).

## 1. Module layout

New modules only; existing `src/rag`, `src/data`, `src/llm`, `src/eval`, and
`src/state` files are unchanged.

| Module | Holds |
| --- | --- |
| `src/graph/` | state schema, supervisor, worker and finalize nodes, builder, turn runner, health |
| `src/agents/` | agent specs and tool loop, prompts, tools, router adapter, source registry and citation check |
| `src/mcp/` | the shared Tavily Remote MCP client |
| `src/telemetry/` | trace events and redaction |
| `src/rag/documents.py` | whole-document reads (`get_document`, `list_documents`) |

`src/config.py` and `.env.example` gain eight additive settings (Section 7).

## 2. Supervisor and routing

1. One structured LLM call per hop (call site `supervisor`, fast tier) returns
   `next_agent`, `subtask`, and `routing_reason`. It sees the conversation, the
   user message, and every agent result of the turn, so it can adapt (for
   example, summarize the PEP a Data Agent query found).
2. The conditional edge `route_from_state` reads only `next_agent`; any unknown
   value goes to `finalize` (ORCH-04, ORCH-09).
3. Failure handling in the orchestration layer:
   - model failure or an unknown route: a deterministic default (Research Agent
     on the first hop, otherwise finish), recorded with `source: "default"`;
   - hop limit `GRAPH_HOP_LIMIT` (6): the supervisor finishes without a model
     call, and the answer says so. The LangGraph recursion limit is set to
     `2 * hop_limit + 5`, above the longest legal turn, so a recursion error never
     reaches the client;
   - turn deadline: agents stop `FINALIZE_RESERVE_SECONDS` before
     `TURN_DEADLINE_SECONDS`, and the supervisor finishes, so the final answer
     keeps its time.

## 3. Agents and the tool loop

1. Three agents with distinct prompts (role, output contract, refusal rule) and
   distinct tool sets, each with a tool no other agent has:
   - Research: `search_corpus`, `tavily_search`, `tavily_extract`;
   - Summary: `list_documents`, `get_document`, `tavily_search`;
   - Data: `describe_schema`, `run_sql`.
2. An invocation runs rounds of the LCEL chain `augment | prompt | routed model`.
   The model is bound to exactly the agent's tools; a call to any other tool is
   rejected and never run (SEC-03). Calls in one round run concurrently; their
   sources are registered in call order, so markers are deterministic.
3. Rounds are stateless: each round re-renders the numbered sources and a tool
   log instead of replaying provider-specific tool messages. That keeps one code
   path valid for all three providers and lets a fallback provider continue a
   loop that another provider started.
4. Loop guards: at most `AGENT_MAX_TOOL_ROUNDS` (3) rounds with tool calls, then
   one round without tools; at most `AGENT_MAX_TOOL_CALLS_PER_ROUND` (4) calls run
   per round, and extra calls are reported to the model. These end loops; they
   never cap an answer's length, and they are documented in
   `docs/sections/orchestration.md` and `.env.example`.
5. The Data Agent's prompt includes the schema (so its first round can write
   SQL); a rejected query raises `sql_error_count`, which moves the next call to
   `data_sql.escalate` (M3 rule table).
6. License disclosure (ADR 0012): `search_corpus` with a PEP filter and
   `get_document` report a license-excluded PEP as metadata-only; the prompts
   require saying so, and the notice also reaches the final Notes.

## 4. Router integration

1. Every LLM call goes through `LLMExecutor` with an `on_route` listener: the
   supervisor (`astructured`), every agent round (`RoutedChatModel`), and the
   finalize step (`astream`). Each attempt emits an `llm_route` trace event before
   the call and is stored in `llm_routes`; each completed or failed call emits an
   `llm_call` event with attempts, usage, and cost.
2. `RoutedChatModel` is a LangChain chat model backed by the executor. The M2
   chain runs through the router unchanged (`build_rag_chain(retriever,
   RoutedChatModel(...))`); `src/rag/chain.py` is not edited.
3. A finalize call runs on every turn, so every knowledge turn involves at least
   two companies (ADR 0022, T-ROUTE-03).

## 5. Citations

1. Every source read in a turn gets one turn-wide marker: `S#` for corpus chunks
   (chunk ID) and `W#` for web pages (URL). Corpus sources use the M2 `<source>`
   format; the registry is stored in state (`sources`).
2. Each agent answer and the final answer pass one check: a marker that names no
   source of the turn is removed and listed in a `citation_check` trace event's
   `invalid_markers`. The final answer is filtered while it streams. This
   completes RAG-04's "removed and traced" clause in the running system.
3. For corpus markers the check gives the same result as M2's `check_citations`
   (a test compares them).

## 6. Shared Tavily MCP client

1. Streamable HTTP through `langchain-mcp-adapters` (`load_mcp_tools` with a
   connection, one session per call), key only in the `tavilyApiKey` query
   parameter, no local process, no OAuth (MCP-06).
2. Lazy discovery on first use, bounded by `TAVILY_DISCOVERY_TIMEOUT_SECONDS`
   (15) and cached. A failure marks Tavily unavailable with a reason and is
   retried no sooner than `TAVILY_RETRY_AFTER_SECONDS` (60) later. Each call is
   bounded by `TAVILY_CALL_TIMEOUT_SECONDS` (30). Calls never raise: they return a
   status, so the agent answers from the corpus and the final Notes disclose the
   failure (MCP-07).
3. The agents see a fixed tool schema for `tavily_search` and `tavily_extract`
   (so bindings are inspectable even when Tavily is down); arguments are passed
   through after dropping any the discovered schema does not define.
4. Secrets: traces, state, health, and errors show the URL without its query;
   failure details are fixed text plus an exception class and HTTP status; the
   `httpx`, `httpcore`, and `mcp` loggers are turned off (the MCP client logs its
   endpoint at DEBUG and httpx logs request URLs at INFO, both verified in the
   installed sources); a log filter scrubs anything that still reaches a root
   handler.

## 7. Settings added (all additive, with defaults)

`GRAPH_HOP_LIMIT=6`, `TURN_DEADLINE_SECONDS=240`, `FINALIZE_RESERVE_SECONDS=60`,
`AGENT_MAX_TOOL_ROUNDS=3`, `AGENT_MAX_TOOL_CALLS_PER_ROUND=4`,
`TAVILY_DISCOVERY_TIMEOUT_SECONDS=15`, `TAVILY_CALL_TIMEOUT_SECONDS=30`,
`TAVILY_RETRY_AFTER_SECONDS=60`. The turn deadline stays inside the planned Cloud
Run request timeout of 300 seconds. M6 may tune them (REL-03).

## 8. Trace

Trace events go to LangGraph's custom stream through a per-turn `Tracer` in the
runtime context. Each has an envelope (`kind`, `type`, `seq`, `turn_id`, `at`,
`elapsed_ms`) that payloads may not override, and passes through the redactor.
Types: `turn_start`, `node_start`, `node_end`, `agent_route`, `llm_route`,
`llm_call`, `tool_call`, `rag_retrieval`, `mcp_discovery`, `mcp_tool_call`,
`agent_error`, `citation_check`, `notice`, `turn_end`. Answer tokens,
`token_reset`, and resolved citations are separate stream items for M5.

## 9. Proposal for the coordinator (adopted by ADR 0024 as RAG-10 and T-RAG-08)

Add a requirement and a check:

- Requirement (RAG section): "Every `[S#]` and `[W#]` marker in a finalized
  answer maps to a chunk retrieved or a web result read in that turn; any other
  marker is removed before the user sees it and listed in the trace."
- Check: an offline test feeding valid, invalid, grouped, and partial markers
  through the streaming and final checks, plus a graph turn whose final answer
  contains invalid markers (both exist:
  `tests/app/test_agent_sources.py`), and a live spot check in M8.

Editing `REQUIREMENTS.md` and `TEST_PLAN.md` needs the coordinator's approval.

## Alternatives considered

- **A supervisor that plans all steps once.** Fewer model calls, but it cannot
  adapt to results (a summary of the PEP a query found) and reads less like a
  supervisor routing on state. Not chosen.
- **Classic tool loops that replay tool messages.** Provider-specific message
  shapes would break when a fallback provider takes over mid-loop. Not chosen.
- **Binding the discovered MCP tools directly.** Bindings would vanish when
  Tavily is down, so T-MCP-01 would depend on the network. Not chosen.
- **LangGraph's prebuilt ReAct agent.** It hides the per-call routing and trace
  hooks M3 requires. Not chosen.
- **Storing every trace event in state.** It would bloat checkpoints (Firestore
  has a 1 MiB document limit, ADR 0009). Route decisions, errors, and sources are
  stored; the full trace is streamed.

## Consequences and risks

- **Latency.** A corpus question takes about five model calls (supervisor,
  two research rounds, supervisor, finalize). The live run (T-ORCH-07) measures
  time to first token; M9 reports it. If it is too slow, options are a cheaper
  research first round or fewer supervisor calls; each changes routing and needs
  a decision.
- **Grading: loop guards.** The tool-round and calls-per-round guards could be
  read as call budgets. They are documented loop guards that always end in an
  answer. Risk low.
- **Grading: RAG evaluation path.** The Research Agent synthesizes corpus and web
  sources in its own LCEL round chain, built from the M2 source format and
  citation rule; the M2 `build_rag_chain` also runs through the router. M9 must
  decide which path RAGAS evaluates and say so.
- **Unverified until live.** The text layout of Tavily's real results, Gemini
  tool calling with these schemas, and each agent's tool choices with real models
  are tested offline only with labeled doubles. T-ORCH-07, T-MCP-03 (live), and
  T-MCP-04 (live) close that gap after the owner approves the budget.
- **Cosmetic.** A marker removed mid-stream leaves the space before it (the same
  as M2's stream filter).
