# Orchestration: Supervisor Graph, Agents, and Shared MCP Tools

This section documents the LangGraph supervisor graph in `src/graph/`, the three
specialized agents in `src/agents/`, and the shared Tavily MCP client in
`src/mcp/`. It is the source for the orchestration parts of
`docs/architecture.md` (M10). The tables between `<!-- ...:begin -->` and
`<!-- ...:end -->` markers are compared with the code by
`tests/app/test_orchestration_doc.py` (T-DOC-02 and drift checks), so they cannot
drift apart silently. ADR 0023 records the design decisions.

## 1. Graph

```mermaid
flowchart TB
  START((START)) --> SUP["supervisor<br/>writes next_agent, routing_reason, subtask"]
  SUP -- "next_agent = research" --> RA["research<br/>Research Agent"]
  SUP -- "next_agent = summary" --> SA["summary<br/>Summary Agent"]
  SUP -- "next_agent = data" --> DA["data<br/>Data Agent"]
  SUP -- "next_agent = finish (or unknown)" --> FIN["finalize<br/>streams the answer"]
  RA --> SUP
  SA --> SUP
  DA --> SUP
  FIN --> END((END))
  RA -. "search_corpus" .-> IDX[("Chroma index + FTS5")]
  RA -. "tavily_search, tavily_extract" .-> TV["Tavily Remote MCP"]
  SA -. "tavily_search, tavily_extract" .-> TV
  SA -. "get_document, list_documents" .-> IDX
  DA -. "describe_schema, run_sql (read-only)" .-> DB[("PEP metadata SQLite")]
```

- **Pattern: supervisor.** Workers return only to the supervisor; there is no
  worker-to-worker edge. The conditional edge `route_from_state` reads only
  `state["next_agent"]` and sends any unknown value to `finalize`.
- **State-driven routing.** At every hop the supervisor makes one structured LLM
  call (call site `supervisor`, fast tier) that sees the conversation, the user
  message, and every agent result of the turn, and returns `next_agent`,
  `subtask`, and `routing_reason`. Which agents run, in what order, and how often
  is decided per turn; nothing is a fixed sequence.
- **The supervisor and finalize steps are orchestration.** They do not count
  toward the three specialized agents.

## 2. State schema

`messages` carries the conversation across turns and is checkpointed per session.
Every other field describes the current turn. At the start of a turn,
`turn_input()` resets the per-turn lists with LangGraph's `Overwrite`, which
bypasses their append reducers.

<!-- state-schema:begin -->
| Field | Type | Written by | Purpose |
| --- | --- | --- | --- |
| `messages` | list of messages, `bounded_messages` reducer (`add_messages`, then the newest 40 messages and at most 400,000 bytes of UTF-8 text; ADR 0040, ADR 0044) | turn input, finalize | The conversation: each user message and each final answer |
| `turn_id` | string | turn input | Identifies the turn in state, trace events, and message IDs |
| `query` | string | turn input | The current user message |
| `next_agent` | string: `research`, `summary`, `data`, `finish`, or empty before the first route | supervisor | The only field the conditional edge reads; any other value goes to finalize |
| `routing_reason` | string | supervisor | Why the supervisor chose `next_agent` |
| `subtask` | string | supervisor | The self-contained instruction given to the next agent |
| `hop_count` | integer | supervisor | Agent delegations so far in this turn; the hop limit ends the turn |
| `route_history` | list, append reducer | supervisor | Every routing decision of the turn, with its source (`llm`, `default`, `hop_limit`, `deadline`, `duplicate_guard`) |
| `agent_results` | list, append reducer | workers | One entry per agent run: status, answer, markers, tools used, notices, error, providers |
| `agent_errors` | list, append reducer | workers, supervisor, finalize | Captured failures: agent, tool, error kind, safe detail, hop |
| `sources` | list, append reducer | workers; finalize stores them without text | The turn's sources with turn-wide markers: `S#` chunks (chunk ID) and `W#` web pages (URL); the checkpoint keeps every field but the text (ADR 0044) |
| `llm_routes` | list, append reducer | supervisor, workers, finalize | Every `llm_route` decision of the turn, one per LLM call attempt |
| `notices` | list, append reducer | supervisor, workers | Degradations to disclose (web search failed, metadata-only PEP, hop limit) |
| `citations` | list | finalize | Resolved citations of the final answer (marker, chunk ID or URL, title) |
| `final_answer` | string | finalize | The answer as streamed, plus the Notes section |
| `answer_status` | string | finalize | `answered`, `partial` (failures disclosed), or `fallback` (finalize model unavailable) |
<!-- state-schema:end -->

## 3. Agents and tools

<!-- agents:begin -->
| Agent | Call site | Tools | Responsibility |
| --- | --- | --- | --- |
| Research Agent | `research_synthesis` | `search_corpus`, `tavily_search`, `tavily_extract` | Grounded answers that combine the PEP corpus with live web results, citing [S#] chunks and [W#] pages. |
| Summary Agent | `summary` | `list_documents`, `get_document`, `tavily_search`, `tavily_extract` | Summaries of whole PEPs, of a web page the user gives, of text the user pastes, or of recent web coverage, with every point cited. |
| Data Agent | `data_sql` | `describe_schema`, `run_sql` | Counts, filters, lists, and timelines over PEP metadata with read-only SQL. |
<!-- agents:end -->

- Each agent has its own system prompt (`src/agents/prompts.py`) with a distinct
  role, output contract, and refusal rule, and its own tool set. Each tool set
  contains a tool no other agent has. An agent's model is bound to exactly its
  tools; a call to any other tool is rejected and never run.
- **Tool loop.** An agent invocation runs rounds of the LCEL chain
  `augment | prompt | routed model`: the turn's numbered sources and the tool log
  are rendered into the prompt, and `RoutedChatModel` routes the call through
  `LLMExecutor` with the agent's tools bound. The model may answer at once (a
  no-tool answer is allowed) or call tools; calls in one round run concurrently,
  each bounded by a 60-second tool limit (less when the agent's deadline is near),
  and are recorded in call order as soon as they and every earlier call finish, so
  finished work survives a later timeout. A tool that times out or raises becomes a
  tool error; the agent keeps working.
- **Loop guards (ADR 0025, ADR 0029).** At most `AGENT_MAX_TOOL_CALLS_PER_ROUND`
  calls run per round. Every call that is not run emits a `tool_call` event with
  status `not_run` and the reason, and gets a line in the answer's Notes: calls over
  that limit add one notice per round naming them, and a call to a tool the agent
  does not have, or with invalid arguments, adds an `agent_errors` entry
  (`tool_not_run`). A call whose arguments are not valid JSON is one of these, and
  its round counts as a tool round (ADR 0031). A message whose only calls are
  malformed has no text and no valid call, so the executor treats it as an empty
  response and falls back to the next provider. After `AGENT_MAX_TOOL_ROUNDS` rounds with tool calls, an
  answer round follows with the tools still bound, but nothing it asks for runs, so
  the agent always answers from what it has. An agent that simply answers there
  gives an ordinary answer: using every round is not a failure (rubric audit
  G1/G68, ADR 0044). Only if it still asks for tools are those calls traced
  `not_run`, with a notice and a line in the answer's Notes (ADR 0025). The text
  sent with those calls is a preamble ("Let me check one more source..."), not an
  answer, so it is dropped, and one last call without tools writes the answer from
  what the agent gathered (review finding B5).
- **History.** Earlier turns reach the prompts without their `[S#]`/`[W#]` markers
  and without their Notes sections, because markers are numbered per turn and Notes
  describe that turn's failures (review finding R4).
- **RAG path.** `search_corpus` runs the M2 hybrid retriever (vector similarity
  plus BM25, fused by RRF). Chunks are rendered with the M2 `<source>` format and
  cited by `[S#]`; the answer passes the citation check. The M2 chain
  (`build_rag_chain`) also runs through the router with `RoutedChatModel`.
- **Citation check (RAG-04, RAG-10).** A marker is kept only if it names a source
  of the turn; any other marker is removed and listed in a `citation_check` event.
  Groups (`[S1, W2]`, ranges, case variants) are normalized to `[S1][W2]`. While
  the final answer streams, a group that has begun (`[`, a source letter, a
  number), or a prefix of one with any amount of whitespace, is held until it
  closes or the answer ends, however long it is.
  - A group still open at the end is checked like a closed one if it follows the
    group grammar without its closing bracket. It may end in one dangling
    separator or letter cut off by the end (`[W2`, `[S1, S9`, `[S9, S`,
    `[S9 to`). Any other unclosed `[` stays text, and the open tail is found
    before closed groups are removed (ADR 0032).
  - Marker characters are ASCII in every pattern: S and W in either case, ASCII
    digits, and ASCII whitespace.
  - The filter holds trailing whitespace, so the streamed text equals the stored
    answer, also when a citation repair starts an empty answer.
  - The invalid markers stay listed after a citation repair and after a provider
    fallback discards a streamed attempt (ADR 0029, ADR 0031).
  - Every marker pattern runs in linear time, and the filter classifies a held
    tail incrementally. A group item never starts with whitespace, and a
    committed test shows the patterns match exactly what the earlier ones did
    (ADR 0031, ADR 0032).
- **License disclosure (ADR 0012, ADR 0027).** When `search_corpus` is filtered
  to, or `get_document` is asked for, one of the 34 PEPs whose text is excluded by
  the license gate, the tool reports that the PEP exists but that its text is not
  in the local licensed corpus, so only its header facts are available locally.
  The agent prompts require saying so and never claiming the PEP does not exist.
  Ordinary live web research stays allowed: an agent may read a public page about
  the PEP and cite it as a `[W#]` web source. The excluded text is never chunked,
  embedded, or stored.
- **Data Agent SQL.** `run_sql` is the M2 read-only SQL tool (`mode=ro`
  connection, authorizer, one statement, 3-second limit, 200-row cap with a
  notice). Any SELECT over the schema is allowed. A rejected query increments
  `sql_error_count`, which moves the next Data Agent call to the reasoning tier
  (`data_sql.escalate`).

## 4. MCP tool sharing

- **Server and transport.** Tavily Remote MCP at `https://mcp.tavily.com/mcp/`,
  Streamable HTTP through `langchain-mcp-adapters`, with the key only in the
  `tavilyApiKey` query parameter. There is no local MCP process and no OAuth.
- **Shared tool.** `tavily_search` is bound to two agents and called in
  different contexts:
  - the Research Agent calls it to ground a factual answer (current events,
    releases, facts outside the PEPs);
  - the Summary Agent calls it to collect recent coverage of a topic to summarize
    (typically `topic: "news"` with a `time_range`).
  Both use one `TavilyMCP` client: one discovery, one tool name, one trace format.
  Every call emits an `mcp_tool_call` trace event naming the agent, server,
  endpoint (without its query string), tool, arguments, latency, status, and
  result count.
- **Why share one tool.** Live web search is one capability with one cost and
  one failure mode. Sharing the MCP tool keeps a single credential, a single
  discovery, and one degradation path, while each agent applies it to its own
  task. Both agents also have `tavily_extract` for reading whole pages: the Research
  Agent when search snippets are not enough, the Summary Agent for a page the user
  asks it to summarize (rubric audit G70/G78, ADR 0044). The Summary Agent also
  summarizes text the user pastes into the message, without a tool, and attributes
  each point to "(your text)" instead of a marker.
- **Availability.** Discovery is lazy (first use), bounded by
  `TAVILY_DISCOVERY_TIMEOUT_SECONDS`, and cached. A failure marks Tavily
  unavailable with a reason (`/health` shows it) and is retried no sooner than
  `TAVILY_RETRY_AFTER_SECONDS` later. The app's background warm-up discovery is the
  exception: its failure marks Tavily degraded without that window, so the first
  request discovers again (ADR 0044). A failed call returns a status instead of
  raising: the agent answers from the corpus, the failure is recorded in
  `agent_errors`, and the final answer's Notes say web search failed.
- **Call-level failures (ADR 0026).** Tavily's remote server lists its tools even
  with a bad key and returns HTTP errors such as 401 as a JSON error object inside a
  successful tool result; such payloads count as failures. An auth failure (401,
  403) makes Tavily unavailable at once, so no further request is sent within the
  retry delay. A transient failure (5xx, 429, a timeout, a connection or session
  error, a tool error) makes it degraded; three in a row open a breaker for the
  retry delay. A success clears the state. Health shows `unchecked` before first
  use, `ok` when available, and `degraded` otherwise.
- **HTTP 429 (ADR 0030).** A `tools/call` that gets HTTP 429, as an HTTP status or
  inside a successful result, is retried once (`TAVILY_RATE_LIMIT_RETRIES`). The
  client waits for Retry-After when the server sends it, or 1.5 seconds otherwise,
  never longer than `TAVILY_RATE_LIMIT_MAX_WAIT_SECONDS`. It retries only when at
  least 2 seconds remain inside `TAVILY_CALL_TIMEOUT_SECONDS` and the tool call's
  deadline, which the agent loop derives from the turn deadline, so it never waits
  past either. A call counts once toward the breaker, however many attempts it
  makes. No other status is retried, including the plan-limit codes 432 and 433,
  and discovery is not retried. Because the MCP client can lose a failed request's
  status (a 429 on `notifications/initialized` surfaces as `ClosedResourceError`),
  an httpx response hook records each response's request method, status, and
  Retry-After value, and nothing else, for the current attempt. Only a POST
  answered with 429 fills in a lost status. The client's GET event stream and its
  closing DELETE are side requests that a server may answer with 405 or 429
  without failing the call, so they never change how a call failed (ADR 0032). If
  Tavily becomes unavailable while a retry waits, the retry is not sent. A result
  that cannot be read is a tool error, never an exception (ADR 0031).
- **Secrets.** The key reaches only the MCP client. Traces, state, health, and
  errors show the URL without its query string; failure details are fixed text
  plus an exception class and HTTP status; the `httpx`, `httpcore`, and `mcp`
  loggers are turned off, because they print request URLs.

## 5. LLM calls and routing

Every LLM call goes through `LLMExecutor` (`src/llm/`) with an `on_route` listener,
so each attempt is preceded by an `llm_route` trace event and stored in
`llm_routes`. The routing table is in `docs/sections/llm-routing.md`.

| Step | Call site | Typical rule |
| --- | --- | --- |
| Supervisor (each hop) | `supervisor` | `supervisor.fast` (Gemini) |
| Research Agent rounds | `research_synthesis` | `research.grounded` (OpenAI); `research.long_context` (Anthropic) over 12,000 context tokens |
| Summary Agent rounds | `summary` | `summary.long_context` (Anthropic) |
| Data Agent rounds | `data_sql` | `data_sql.fast` (Gemini); `data_sql.escalate` (OpenAI) after a rejected query |
| Finalize (every turn) | `finalize` | `finalize.integrate` (OpenAI) with agent results; `finalize.direct` (Gemini) for a trivial reply |

A finalize call runs on every turn, so every knowledge turn involves at least two
companies (ADR 0022).

## 6. Failure handling

| Failure | Where it is caught | Result |
| --- | --- | --- |
| Provider error, timeout, refusal, invalid output | `LLMExecutor` | Falls back to the next provider in the tier (`fallback` dimension) |
| A provider stalls on a non-streaming call | `LLMExecutor` | The attempt ends at `LLM_ATTEMPT_TIMEOUT_SECONDS` (45 s) and falls back; a cut caused by the turn deadline is `deadline`, which never opens a healthy provider's circuit |
| A tool stalls or raises | agent tool loop | Tool error after the tool limit; the other calls' results are kept |
| Every provider fails for an agent call | worker node | Agent result `failed`, `agent_errors` entry, `agent_error` event; the supervisor continues |
| Tool failure (retrieval, MCP, database) | agent tool loop | Tool reports a status to the model; `agent_errors` entry; agent continues |
| Any other exception in an agent, including reading state or assembling the result | worker node | Agent result `failed` with the exception class only |
| Supervisor model fails or returns an unknown route | supervisor node | Default route: Research Agent on the first hop, otherwise finish |
| Any other exception in the supervisor step (its prompt, the repeat check) | supervisor node | The same default route, with an `agent_errors` entry `supervisor_exception`; finished agent results still reach the answer (ADR 0044) |
| Supervisor never finishes | supervisor node | Finishes at the hop limit with a notice; LangGraph's recursion limit is set above the longest legal turn |
| Supervisor repeats a delegation | supervisor node | The same agent with the same subtask in one turn finishes the turn (`source: duplicate_guard`) with a notice |
| Final answer drops every citation the agents gave | finalize node | A `Sources:` line lists the agents' cited markers, the status is `partial`, and a Note says so |
| Turn deadline near | supervisor and worker nodes | Workers stop at the deadline minus the finalize reserve; the supervisor finishes |
| Finalize model fails on every provider, or finalize raises | finalize node | The agents' checked results are shown directly with a notice; invalid markers of the discarded text stay traced |
| Any other exception in the finalize step (its prompt, the citation repair, the Notes) | finalize node | The same fallback answer after a `token_reset`, stored as the turn's answer, with an `agent_errors` entry `finalize_exception` (ADR 0044) |

Every recorded failure and degradation is listed in a fixed **Notes** section at
the end of the answer, so a partial answer always says so.

## 7. Trace events

Each event carries `kind: "trace"`, `type`, `seq`, `turn_id`, `at` (UTC), and
`elapsed_ms` (since the turn started), plus the fields below. Payloads pass
through the redactor. Answer tokens (`token`, `token_reset`) and resolved
citations (`citation`) are separate stream items, not trace events.

<!-- trace-events:begin -->
| Type | Emitted when | Main fields |
| --- | --- | --- |
| `turn_start` | a turn begins | query length, hop limit, turn deadline |
| `state_load` | right after `turn_start` | what the checkpointer holds before the turn: status (`ok`, `empty`, `none`, or `unavailable` with the error kind, after which the turn answers without memory and saves nothing), earlier messages, checkpoint, checkpointer, durable |
| `node_start` | a node starts | node, agent, subtask |
| `node_end` | a node ends | node, status, tools used, next agent |
| `agent_route` | the supervisor decides | hop, next agent, routing reason, subtask, source |
| `llm_route` | before every LLM call attempt | call site, provider, company, model, tier, dimension, rule, signals, candidates, reason |
| `llm_call` | an LLM call ends | call site, provider, model, outcome, attempts with timing, usage, and cost |
| `tool_call` | a non-MCP tool ends, or a call is not run | agent, tool, round, arguments, status (`ok`, `empty`, `error`, or `not_run` with the reason), markers, details |
| `rag_retrieval` | `search_corpus` ends | query, k, PEP filter, retrieval mode, lexical status, notice, timings; per chunk: marker, chunk ID, cosine similarity, vector rank, lexical rank, fused score |
| `mcp_discovery` | a Tavily tool call triggered discovery (`tools/list`) | agent, server, endpoint, transport, status (the discovery outcome: `ok` or `failed`), tools, error kind, latency |
| `mcp_tool_call` | a Tavily tool call ends | agent, server, endpoint, transport, tool, arguments, status, latency, result count, error kind, attempts (requests sent), seconds waited before a 429 retry |
| `agent_error` | a failure is captured | agent, tool, error kind, safe detail, hop |
| `citation_check` | an agent answer or the final answer is checked | stage, status, valid markers, invalid markers (all removed from the answer, also before a repair), invalid markers of discarded attempts (final stage), whether a Sources line was added |
| `notice` | a degradation is announced | text |
| `state_save` | right before `turn_end` | the turn's own write outcome and what memory then holds: status (`ok`, `unchanged`, `empty`, `none`; `not_used` after an unreadable store; `failed` with the error kind, the store keeping the conversation as before the turn; `skipped` for a stopped turn; `not_checked` when the read-back after a confirmed write timed out), write, messages, latest checkpoint, checkpointer, durable |
| `turn_end` | a turn ends | status, turn time, hops, agents, providers, companies, answer status |
<!-- trace-events:end -->

## 8. Bounds

These bound waiting and loops. None of them caps the length of an answer.

<!-- bounds:begin -->
| Setting | Default | Meaning |
| --- | --- | --- |
| `GRAPH_HOP_LIMIT` | 6 | Agent delegations per turn; then the turn finishes with a notice |
| `TURN_DEADLINE_SECONDS` | 240 | Wall-clock bound for one turn (Cloud Run timeout is 300 s) |
| `FINALIZE_RESERVE_SECONDS` | 60 | Time kept for the final answer; agents stop this long before the deadline |
| `AGENT_MAX_TOOL_ROUNDS` | 3 | Tool-call rounds per agent invocation; then an answer round whose tool calls do not run (disclosed only if it makes one) |
| `AGENT_MAX_TOOL_CALLS_PER_ROUND` | 4 | Tool calls run per round; extra calls are reported to the model and in the answer's Notes, not run |
| `TAVILY_DISCOVERY_TIMEOUT_SECONDS` | 15 | Bound on Tavily tool discovery |
| `TAVILY_CALL_TIMEOUT_SECONDS` | 30 | Bound on one Tavily tool call |
| `TAVILY_RETRY_AFTER_SECONDS` | 60 | Earliest retry after a failed discovery, an auth failure, or an open breaker |
| `TAVILY_RATE_LIMIT_RETRIES` | 1 | Retries of a Tavily call that got HTTP 429 (0 turns it off) |
| `TAVILY_RATE_LIMIT_MAX_WAIT_SECONDS` | 10 | Longest wait before a 429 retry, capped at run time to the call timeout minus 2 s; the retry also fits in the turn deadline |
| `LLM_ATTEMPT_TIMEOUT_SECONDS` | 45 | One non-streaming model attempt; three must fit into the deadline minus the reserve |
<!-- bounds:end -->

Input-size bounds for text placed into prompts: 6 earlier messages of up to 2,000
characters each, 1,500 characters per agent result shown to the supervisor, 6,000
characters per tool-log entry (with tool arguments cut at 600), 4,500 characters of
rows or lines per SQL or listing result (the counts and any truncation notice come
first, then "N of M rows shown"), 4,000 characters per web search result, and
30,000 characters per extracted page, each cut with a visible marker. Each tool
call is also bounded at 60 seconds. Web URLs other than http and https are dropped
before they can become citations.
