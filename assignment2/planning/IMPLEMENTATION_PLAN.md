# Assignment 2 Implementation Plan

- Stage: M0 planning. Nothing below is implemented or verified yet.
- Inputs: the 16-page handout and seven instructor reference docs, identified by
  SHA-256 in `evidence/a2-source-inputs-20261025.json`. They are read-only and
  stay outside the repository.
- Authority: the handout and its rubric (Section 7) win over this plan. Items marked
  **Owner decision** are proposals until the owner confirms them (ADR 0002).
- Companion files: [MILESTONES.md](MILESTONES.md) (gates),
  [REQUIREMENTS.md](REQUIREMENTS.md) (rubric clause -> requirement -> check),
  [TEST_PLAN.md](TEST_PLAN.md) (every check, grader tasks, held-out protocol).

## 1. Objective and grading

Build and deploy a LangGraph multi-agent system on Google Cloud Run: a supervisor
delegates to at least three specialized agents, at least one agent uses RAG over a
real corpus in Chroma or Pinecone, at least one agent uses Tavily Remote MCP for
live knowledge, LLM calls route across at least two different providers with an
inspectable rationale, and a FastAPI backend streams SSE tokens to a vanilla
HTML/CSS/JS chat page with visible routing, trace, and citations.

| Criterion | Weight | Primary milestones |
| --- | ---: | --- |
| Multi-agent orchestration correctness | 25 | M4, M6 |
| RAG implementation quality | 20 | M2, M9 |
| LLM routing logic | 15 | M3, M9 |
| Frontend usability | 15 | M5, M8 |
| Deployment and scalability | 15 | M6, M7, M8 |
| A2A or MCP tool sharing between agents | 10 | M4, M8 |

There are no bonus criteria. Hierarchical orchestration, A2A, Pinecone, DeepEval,
or a fourth provider earn nothing extra, so they are out of scope unless they
remove a risk.

## 2. Grading lessons applied from Assignment 1

Assignment 1 lost 18.75 points to two deliberate design choices that the README
disclosed. Disclosure did not prevent either deduction.

| Assignment 1 loss | Rule for Assignment 2 | Where it is enforced |
| --- | --- | --- |
| A dependency failure stopped startup; the grader read "must not crash" literally | Every dependency (provider, Tavily, vector store, state store, metadata DB) degrades and reports in every phase: startup, request, and shutdown. Startup makes no network call that can stop the app. | REL-01..REL-04, T-REL-01 fault matrix |
| A read-only filesystem narrowed a capability the handout described; the hidden task needed a write | Never narrow a capability below what the handout or rubric describes. When safety needs a limit, scope it and keep the function. | ADR review checklist, rubric audit in M10 |
| Evaluation used only the author's demo scenario | Keep a list of obvious grader tasks (TEST_PLAN Section 4) and run them, plus an independently authored held-out suite, against the deployed URL. | M6, M8 gates |

Additional literal readings to design for:

- "Same MCP tool invoked by different agents" means the same tool name, for
  example `tavily_search`, not merely the same server.
- "Two or more different providers" must be exercised under normal conditions.
  A fallback-only second provider does not count.
- "Citations link generated answers back to source chunks" means chunk-level IDs,
  not only document titles.
- "README documents deploy commands that a TA can run against a fresh GCP project"
  means every API enablement, IAM grant, store creation, secret, build, and deploy
  step is written out.
- "Responds to arbitrary reasonable queries" means off-topic, greeting, ambiguous,
  multi-part, and follow-up queries must all produce a sensible streamed answer.

## 3. Proposed architecture (ADR 0002, pending owner confirmation)

### 3.1 Shape

```mermaid
flowchart TB
  UI["Browser: static index.html + app.js"] -- "POST /api/chat (SSE)" --> API["FastAPI"]
  API --> G["LangGraph StateGraph"]
  G --> SUP["supervisor (routes via state.next_agent)"]
  SUP -->|research| RA["Research Agent"]
  SUP -->|summary| SA["Summary Agent"]
  SUP -->|data| DA["Data Agent"]
  RA --> SUP
  SA --> SUP
  DA --> SUP
  SUP -->|finish| FIN["finalize (streams answer)"]
  RA -- "search_corpus" --> VS[("Chroma index")]
  SA -- "get_document" --> VS
  RA -- "tavily_search / tavily_extract" --> TV["Tavily Remote MCP"]
  SA -- "tavily_search" --> TV
  DA -- "run_sql (read-only)" --> DB[("SQLite metadata")]
  G -. "every LLM call" .-> R["Router: OpenAI / Gemini / (Anthropic)"]
  G -. "checkpoint per turn" .-> FS[("Firestore")]
```

- Pattern: **Supervisor** (Section 2.2). Workers always return to the supervisor;
  there are no worker-to-worker edges. The supervisor and finalize step are
  orchestration and do not count toward the three agents (Section 2.1).
- Proposed layout, following the instructor docs' reference paths
  (`src/rag/ingest.py`, `src/rag/retriever.py`, `src/eval/ragas_eval.py`) and the
  handout's `uvicorn main:app` entry point:

```text
assignment2/
  main.py                      FastAPI app object for uvicorn main:app
  src/config.py                typed settings; exact model IDs
  src/api/                     routes, SSE framing, request schemas, health
  src/graph/                   state schema, supervisor, builder, failure capture
  src/agents/                  research, summary, data workers and their prompts
  src/llm/                     provider adapters, router, pricing table
  src/rag/                     ingest, chunking, retriever, LCEL chain, citations
  src/data/                    metadata DB builder and read-only SQL tool
  src/mcp/                     Tavily Remote MCP client and tool wrappers
  src/state/                   durable checkpointer or session store
  src/telemetry/               trace events, timings, token usage, redaction
  src/eval/                    ragas_eval.py, latency and cost runners
  static/                      index.html, app.js, styles.css
  docs/                        architecture.md, evaluation.md, cost_analysis.md
  scripts/                     workflow.py, verify_*.py, ingestion entry points
  tests/                       offline unit, contract, and fault tests
  evaluation/                  fixed RAGAS set, held-out suites, results
  Dockerfile  deploy.sh  requirements.txt  .env.example  README.md  PROCESS_LOG.md
```

### 3.2 Agents (distinct tools and distinct prompts)

| Agent | Responsibility | Tools | Default routing |
| --- | --- | --- | --- |
| Research Agent | Grounded answers that combine the corpus with live web facts; cites `[S#]` corpus chunks and `[W#]` web results | `search_corpus` (top-k vector retrieval), `tavily_search`, `tavily_extract` | capability-based by context size and question complexity |
| Summary Agent | Summaries of one or more corpus documents, or of recent web coverage, preserving citations | `get_document` (all chunks of a document in order), `list_documents`, `tavily_search` | long-context tier |
| Data Agent | Structured questions over corpus metadata (counts, filters, timelines) | `describe_schema`, `run_sql` (read-only SQLite) | cost tier, escalate on invalid SQL |

Distinctness is checked by a test: the three tool sets are pairwise different, and
each system prompt has a different role, output contract, and refusal rule.
**Owner decision D10** offers a fourth agent (Code Agent) as a margin against a
grader judging two agents too similar.

### 3.3 Graph state (documented in `docs/architecture.md`)

| Field | Type | Written by | Purpose |
| --- | --- | --- | --- |
| `messages` | message list with an add reducer | API, finalize | Conversation history that is checkpointed |
| `query` | string | API | Current user turn |
| `next_agent` | `research`, `summary`, `data`, or `finish` | supervisor | The conditional edge reads only this field |
| `routing_reason` | string | supervisor | Why that agent was chosen |
| `subtask` | string | supervisor | Instruction passed to the worker |
| `hop_count` | integer | supervisor | Loop guard. At the limit, finish with a notice instead of raising |
| `agent_results` | list with an append reducer | workers | Agent, status, content, citations, provider |
| `agent_errors` | list with an append reducer | workers, router | Sanitized error class and retryability |
| `citations` | list | workers | Chunk ID, document ID, section, URL, snippet |
| `llm_routes` | list | router | One route decision per LLM call |

The hop limit is a correctness guard against supervisor loops. LangGraph's own
recursion limit raises an exception, so the graph must stop first and answer.
It is not an output or call budget.

### 3.4 LLM routing (hybrid: cost and capability)

| Call site | Signals read from state | Rule | Dimension |
| --- | --- | --- | --- |
| Supervisor routing | always short structured output | cheap fast tier | cost |
| Data Agent SQL | schema size, prior SQL error | cheap tier; escalate to capable tier after a validation error | cost, then capability |
| Research synthesis | retrieved context tokens, part count, comparison or multi-step wording | at or under threshold: cheap tier; over: capable tier | capability |
| Summary | document token count | long-context capable tier | capability |
| Finalize | number of agent results, total context | one short result: cheap tier; integration of two or more results: capable tier | hybrid |
| Any call | provider error, timeout, or open circuit | next healthy provider in a fixed order | fallback |

Proposed tiers (**Owner decision D2**): cheap tier Google Gemini Flash, capable
tier OpenAI GPT, optional long-context tier Anthropic Claude Sonnet. Every LLM
call emits an `llm_route` trace event with call site, provider, exact model ID,
dimension, rule ID, signals, candidate list, and a one-line reason. The UI shows
it per turn. A normal multi-agent turn uses at least two providers, so the router
cannot look hard-coded. Thresholds are tuned in M3 and written into the routing
table.

### 3.5 RAG pipeline

1. **Ingestion**: fetch the corpus at a pinned source revision, verify it against
   a checksum manifest, parse document headers into metadata, and clean the text.
2. **Chunking**: section-aware. Split on document headings first, then use a
   recursive character splitter (starting point 1,200 characters with 150 overlap,
   tuned in M2). Prefix each chunk with its document title and section path. IDs
   are stable, for example `pep-0008#s04-c02`.
3. **Embedding and storage**: OpenAI `text-embedding-3-small` (the reference
   choice; verify in M1) into an embedded Chroma `PersistentClient` collection
   with cosine distance. The index is generated, ignored by Git, excluded from the
   ZIP, and baked into the image.
4. **Retrieval**: top-k vector similarity (k = 5 to start), with an optional
   metadata filter when the query names a document number.
5. **Augmentation**: an LCEL chain renders numbered sources `[S1]..[Sk]` with chunk
   IDs into a template that requires a citation on every claim and an explicit
   "not in sources" answer.
6. **Generation**: the routed model answers. A post-check maps each `[S#]` marker
   to a retrieved chunk ID, drops invalid markers, and records them in the trace.
   Citation frames go to the UI.

The same ingestion run builds the Data Agent's SQLite metadata table, so all three
agents work over one coherent domain.

### 3.6 Live knowledge and MCP tool sharing

- Tavily Remote MCP at `https://mcp.tavily.com/mcp/?tavilyApiKey=<key>`, Streamable
  HTTP, through `langchain-mcp-adapters` (Sections 2.5 and 3.4). There is no local
  MCP process and no OAuth.
- Discovery is lazy, with a timeout and retry, and its result is cached. A failed
  discovery marks Tavily unavailable in `/health` and in the trace. The app still
  starts, and agents answer from the corpus with a notice.
- The URL contains the key. Logs and traces show the endpoint with the query string
  removed, and HTTP client logging is configured so the URL is never printed.
- Sharing: `tavily_search` is bound to the Research Agent (grounding a factual
  answer) and to the Summary Agent (collecting recent coverage to summarize).
  Every call emits an `mcp_tool_call` trace event naming the agent, server, tool,
  sanitized arguments, latency, and status.

### 3.7 API, SSE, and frontend

- `POST /api/chat` with `{query, session_id}` returns `text/event-stream` frames
  `token`, `trace`, `citation`, `error`, and `done`, as in the instructor's
  frontend prompt. Trace types: `node_start`, `node_end`, `agent_route`,
  `llm_route`, `rag_retrieval`, `mcp_tool_call`, `state_load`, `state_save`,
  `agent_error`.
- Tokens stream from the final LLM call as they arrive. Headers disable caching
  and proxy buffering. An unexpected exception becomes an `error` frame followed by
  `done`, never a dropped connection.
- `GET /health` reports per-dependency status and returns 200 when degraded.
  `GET /` serves the static page.
- The page uses `fetch()` with a `ReadableStream` reader. Panels: chat,
  per-turn routing summary (agents, providers, reasons), a trace timeline with
  colored badges and expandable details, and citations linking to the source URL
  plus chunk ID. Submit is disabled while streaming. It also has Reset (new
  session), a wake-up notice for a slow first byte, and visible errors.

### 3.8 State and persistence

- **Owner decision D3**: claim multi-turn memory, backed by Firestore, the
  reference's canonical path. Graders using a chat UI will naturally ask
  follow-up questions.
- Implementation choice is made in M1: a maintained LangGraph Firestore
  checkpointer if one is compatible, otherwise a small Firestore session
  transcript store that feeds the last turns into state. Either way the design
  is documented and verified behaviorally.
- Local development uses an in-memory or SQLite checkpointer and never claims
  durability.
- If Firestore is unavailable, the turn still runs without memory, the trace shows
  `state_unavailable`, and `/health` shows degraded.
- Live proof: write a turn, force a new instance (new revision or scale to zero),
  then ask a follow-up that depends on the earlier turn.

### 3.9 Deployment

- Dockerfile: multi-stage `python:3.13-slim`, non-root user, `uvicorn main:app`
  binding `0.0.0.0:$PORT`, with dependencies from `requirements.txt`. It contains
  the generated index and metadata DB, and no `.env`, keys, or `node_modules`.
- `deploy.sh`: Cloud Build to Artifact Registry, then deploy by digest. Settings:
  `--timeout 300`, `--concurrency 10`, `--min-instances 0`, `--max-instances 3`,
  and memory sized from the measured index (1 GiB minimum). A startup probe hits
  `/health`. The runtime service account gets only the roles it needs.
- Credentials (**Owner decision D6**): Secret Manager references, recommended, or
  the Assignment 1 method of `--set-env-vars` from a sourced `.env`. Either way,
  values are never printed or committed.
- The handout's `gcr.io` example predates Artifact Registry. Assignment 1 used
  Artifact Registry successfully; the README gives the exact commands.

### 3.10 Evaluation

- RAGAS: faithfulness, answer relevance, context precision, and context recall
  over a fixed set of about 25 corpus questions with reference answers, authored
  independently and frozen. The judge model is pinned.
- Latency per query: retrieval, each LLM call, tools, total, and TTFT, measured on
  both the server side and the client side against the live URL. Cold start comes
  from a forced new instance and is reported separately from warm p50 and p95.
- Cost per query: token usage from SDK responses times dated provider prices, plus
  embedding and Tavily usage, reconciled with actual bills where available.
- Provider comparison: the same question set with an evaluation-only provider
  override, which is never exposed in production, comparing quality, latency,
  and cost.

## 4. Owner decisions needed

Each decision lists the recommendation first, then the main grading and technical
risk.

| ID | Decision | Recommendation | Risk if chosen differently |
| --- | --- | --- | --- |
| D1 | Corpus | Python Enhancement Proposals (PEPs) at a pinned revision. They are public domain or CC0 (to verify), number several hundred structured documents, and have header metadata that feeds the Data Agent. Alternatives: LangChain/LangGraph docs (MIT), or the NIST AI publications (public domain, PDF parsing). | A small or unstructured corpus loses RAG credit ("five-file toy"). A license-unclear corpus is an integrity risk. |
| D2 | Providers | OpenAI plus Google Gemini at minimum; add Anthropic if you have a key, for a three-way comparison. Which API keys do you hold? | One provider, or two models from one provider, earns no routing credit. |
| D3 | Multi-turn state | Claim it, with Firestore | Stateless is allowed but looks broken on natural follow-ups. Claiming it without durable storage is a named partial-credit trap. |
| D4 | Vector store | Embedded Chroma baked into the image | Pinecone adds an external dependency and key, and a new startup failure mode, for the same grade. |
| D5 | Criterion 6 path | MCP tool sharing through Tavily (the reference path) | A2A needs Agent Card discovery, task lifecycle, and streaming, for the same 10 points. |
| D6 | Credential delivery | Secret Manager | `--set-env-vars` worked in Assignment 1 but stores values in the service configuration. |
| D7 | Root-level changes | Approve a root GitHub workflow for Assignment 2 CI, and root README/AGENTS.md updates, in a separate small PR | Without CI, the PR-only workflow loses its exact-head check. These files are outside `assignment2/`. |
| D8 | Early Cloud Run SSE spike in M1 | Yes: a throwaway hello-world SSE service, deleted afterwards | Finding a streaming or buffering problem only in M8 is costly. |
| D9 | Due date | Please give the Brightspace due date so milestones can be scheduled | Unknown deadline. |
| D10 | Fourth agent | No by default. Revisit after M4 if two agents look too similar | More scope and more failure surface. |
| D11 | Region | `us-west2` (Los Angeles), as in Assignment 1 | The handout example uses `us-west1` (Oregon); both are valid. |

## 5. Milestone path

M0 plan and workflow -> M1 compatibility -> M2 RAG and M3 router (independent,
can run in parallel with separate file ownership) -> M4 graph, agents, and MCP ->
M5 API and UI -> M6 state, resilience, and held-out acceptance -> M7 container ->
M8 Cloud Run -> M9 evaluation -> M10 documentation and submission. Gates are in
[MILESTONES.md](MILESTONES.md). As in Assignment 1, native local acceptance comes
before the container, and the container before cloud deployment. The optional M1
SSE spike (D8) is the only earlier cloud action, and it needs owner approval.

## 6. Risk register

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Provider model IDs or SDKs change before submission | Startup or call failures | Verify IDs in M1 and again before release; pin exact versions. |
| Cloud Run buffers SSE or times out long turns | Streaming looks broken (partial credit) | D8 spike, no-buffer headers, timeout 300, live TTFT check |
| Cold start exceeds the client patience | "Cold-start causes visible failures" | No blocking network work at startup, index baked in, UI wake-up notice, measured in M8 |
| RAGAS version incompatible with the LangChain pins | No metrics (partial RAG credit) | M1 compatibility probe; keep the evaluation environment pinned too |
| Supervisor loops or picks no agent | Graph error or empty answer | Hop limit with graceful finish; structured output validation and a default route |
| Tavily key leaks through the URL in logs | Credential exposure | Redaction tests; HTTP client logging off; Gitleaks on history and images |
| Text-to-SQL abuse in the Data Agent | Data damage or denial of service | Read-only connection, SQLite authorizer allowing reads only, statement time limit, row cap with a notice |
| Grader asks something outside the corpus | Looks like a failure | Router to the Research Agent with Tavily; arbitrary-query held-out suite |
| Spend runaway | Cost | Max instances 3, provider-side spend limits set by the owner, bounded evaluation runs |
