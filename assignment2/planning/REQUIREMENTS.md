# Requirements and Rubric Traceability

Every full-credit clause, every partial-credit or no-credit trap, and every
handout must-have in the Assignment 2 handout appears below. Each row gives a
requirement ID, at least one check ID from [TEST_PLAN.md](TEST_PLAN.md), and the
milestone that must pass it. Section references point to the handout.

A row is satisfied only when its checks pass with linked evidence. Listing the
intended behavior does not satisfy a row. Status lives in the M10 rubric audit
(T-AUDIT-01), not in this file.

Trap rows (marked `trap`) restate a partial-credit or no-credit condition as
something that must not happen.

## 1. Multi-agent orchestration correctness (25%, Section 7.2)

| ID | Source clause | Requirement | Checks | Milestone |
| --- | --- | --- | --- | --- |
| ORCH-01 | "LangGraph state graph compiles and executes end-to-end" | The `StateGraph` compiles and a turn runs from START to END through the API. | T-ORCH-01, T-ORCH-02, T-LIVE-01 | M4, M8 |
| ORCH-02 | "Supervisor OR Hierarchical pattern implemented cleanly" | Supervisor topology: workers return only to the supervisor, and no worker-to-worker edges exist. | T-ORCH-01 | M4 |
| ORCH-03 | "three or more specialized agents with distinct tool access and distinct system prompts"; Section 2.1 | At least three workers, not counting the supervisor or finalize, with pairwise-distinct tool sets and distinct prompts. | T-ORCH-03, T-ORCH-07 | M4 |
| ORCH-04 | "Supervisor routes to workers based on inspectable state fields" | The conditional edge reads only `state.next_agent`. `routing_reason` is stored and traced. | T-ORCH-04, T-UI-03 | M4, M5 |
| ORCH-05 | "failure of a worker node does not crash the graph" | Worker exceptions, provider errors, MCP errors, retrieval errors, and timeouts are captured in state. The supervisor continues and the answer discloses the failure. | T-ORCH-05, T-REL-01 | M4, M6 |
| ORCH-06 | "State schema documented in docs/architecture.md" | The documented fields match the code's state schema. | T-DOC-02 | M4, M10 |
| ORCH-07 | trap: "Agents that are cosmetic labels on the same underlying LLM call with the same tool access" | No two agents share an identical tool set and prompt. Each is invoked for a different task class. | T-ORCH-03, T-ORCH-07 | M4 |
| ORCH-08 | trap: "one or more transitions/delegations are hard-coded rather than state/task driven" | No fixed worker sequence. Different queries produce different routes. | T-ORCH-04, T-LIVE-04 | M4, M8 |
| ORCH-09 | trap: "Missing failure-mode handling in the orchestration layer" | A hop limit finishes gracefully, and an unknown route falls back to a default. | T-ORCH-05, T-ORCH-06 | M4 |
| ORCH-10 | no-credit: "single agent dressed as multi-agent"; "Selected orchestration mechanism does not execute" | Live traces show several agents executing in one deployed system. | T-LIVE-04 | M8 |

## 2. RAG implementation quality (20%, Sections 2.4, 3.3, 3.5, 7.2)

| ID | Source clause | Requirement | Checks | Milestone |
| --- | --- | --- | --- | --- |
| RAG-01 | "Corpus ingested into Pinecone or Chroma" | A reproducible ingestion command loads the corpus into the chosen store. | T-RAG-01, T-RAG-02, T-RAG-07 | M2 |
| RAG-02 | "with a documented chunking strategy" | The chunk size, overlap, boundaries, and ID scheme are documented and match the configuration. | T-RAG-03, T-DOC-03 | M2, M10 |
| RAG-03 | "Retrieve -> augment -> generate pipeline implemented cleanly"; Section 2.4 stages 1-5; Section 3.1 LCEL | Ingestion, storage, top-k retrieval, augmentation, and generation are separate stages composed with LangChain LCEL. | T-RAG-04, T-RAG-06 | M2 |
| RAG-04 | "Citations link generated answers back to source chunks" | Each citation names a chunk ID and its source document. Invalid markers are removed and traced. | T-RAG-05, T-UI-04 | M2, M5 |
| RAG-05 | "RAGAS metrics reported over a fixed test question set with concrete numbers"; Section 2.4 | Faithfulness, answer relevance, context precision, and context recall over a frozen question set, in `docs/evaluation.md`. | T-EVAL-01 | M9 |
| RAG-06 | trap: "augmentation prompt doesn't preserve citations" | The template numbers sources and requires citations. Tests reject an answer that drops them. | T-RAG-04, T-RAG-05 | M2 |
| RAG-07 | trap: "Corpus is a five-file toy without genuine retrieval structure"; Section 2.4 | A real corpus (course readings, papers, technical docs, or public org docs) with enough documents and sections that retrieval matters. | T-RAG-01 | M2 |
| RAG-08 | no-credit: "Keyword search dressed as RAG (no embeddings, no vector similarity)" | Retrieval embeds the query and ranks by vector similarity on every query. Hybrid BM25 fusion (ADR 0015) may add candidates and re-rank, but never replaces the vector path, and each result reports its cosine similarity. | T-RAG-06 | M2 |
| RAG-09 | Section 3.3 embedding model | The embedding model is recorded in the index manifest. Query embeddings use the same model. | T-RAG-02 | M2 |
| RAG-10 | "Citations link generated answers back to source chunks", applied to the final answer (owner decision, ADR 0024) | Every `[S#]` and `[W#]` marker in a finalized answer maps to a corpus chunk or web result read in that turn. Any other marker is removed before the user sees it and listed in the trace. | T-RAG-08 | M4 |

## 3. LLM routing logic (15%, Sections 2.3, 3.2, 7.2)

| ID | Source clause | Requirement | Checks | Milestone |
| --- | --- | --- | --- | --- |
| ROUTE-01 | "Two or more different providers wired into the system" | At least two distinct provider companies are configured and reachable. NVIDIA-only or same-company pairs do not count. | T-ROUTE-01 | M1, M3 |
| ROUTE-02 | "Routing decision inspectable in the UI or trace log - grader can see which provider handled which query and why" | Every LLM call emits an `llm_route` event with provider, exact model, dimension, rule, signals, and reason. The UI shows it per turn. | T-ROUTE-02, T-UI-02 | M3, M5 |
| ROUTE-03 | "Routing rationale documented (cost-based, capability-based, or hybrid)" | `docs/architecture.md` has a routing table that matches the router's rule table. | T-DOC-04 | M3, M10 |
| ROUTE-04 | trap: "Router always picks the same provider under normal conditions"; Papa's rule | Under normal, non-failure conditions, different signals select different providers. | T-ROUTE-03, T-ROUTE-04 | M3, M9 |
| ROUTE-05 | trap: "decision is opaque - grader has to read source code" | Each route reason is human-readable in the UI without opening the code. | T-UI-02 | M5 |
| ROUTE-06 | trap: "Multiple models are configured but they come from only one provider" | The provider set is checked by company, not by model name. | T-ROUTE-01 | M3 |
| ROUTE-07 | no-credit: "Routing configuration exists but is not exercised" | Live traces show both providers handling real calls. | T-LIVE-05, T-ROUTE-04 | M8, M9 |
| ROUTE-08 | Section 3.2 "verify and pin current model IDs"; `.env.example` and source contain exact IDs | No placeholder model IDs remain. They match the M1 verification evidence. | T-ROUTE-06 | M1, M10 |
| ROUTE-09 | Robustness (Assignment 1 lesson) | A provider failure falls back to another provider with a `fallback` reason. | T-ROUTE-05 | M3 |

## 4. Frontend usability (15%, Sections 2.6, 4.3, 7.2)

| ID | Source clause | Requirement | Checks | Milestone |
| --- | --- | --- | --- | --- |
| UI-01 | "FastAPI backend serving SSE/token streams to a vanilla HTML/JS ... chat interface" | Query input and a streaming response area consume `POST /api/chat` through `fetch()` streaming. | T-UI-05, T-UI-06 | M5 |
| UI-02 | "Visible routing decisions per turn" | Each turn shows the agents invoked, the providers routed to, and the reasons. | T-UI-02 | M5, M6 |
| UI-03 | "Inspectable trace log showing orchestration transitions" | An ordered timeline of node, route, retrieval, MCP, and state events with readable labels and expandable details. | T-UI-03 | M5, M6 |
| UI-04 | "Citations for RAG-retrieved content linked to source identifiers" | A citations panel lists each chunk ID and document, with a link to the source. | T-UI-04 | M5, M6 |
| UI-05 | trap: "Response is delivered only after generation completes rather than streaming" | Several token frames arrive before `done`, and the first one arrives well before generation ends. | T-UI-06 | M5, M8 |
| UI-06 | trap: "Trace log exists but is inscrutable" | Trace entries use plain-language labels, with raw JSON only as a detail. | T-UI-03 | M5, M6 |
| UI-07 | no-credit: "Frontend that does not connect to the deployed backend"; "API-only" | The page is served by the same Cloud Run service and uses relative URLs. | T-LIVE-02 | M8 |
| UI-08 | Section 2.6 single HTML page, vanilla JS, no framework, no build step, no `node_modules` in the image | Static files are served by FastAPI, with no framework imports and no build step. | T-UI-01, T-CON-01 | M5, M6, M7 |
| UI-09 | Usability under the grader's natural use | Validation messages, submit disabled while streaming, Reset, visible errors, and a wake-up notice. | T-UI-07 | M5, M6 |

## 5. Deployment and scalability (15%, Sections 2.7, 4, 7.2)

| ID | Source clause | Requirement | Checks | Milestone |
| --- | --- | --- | --- | --- |
| DEP-01 | "Live Cloud Run URL responds to arbitrary reasonable queries"; Papa's rule | A public URL passes the held-out arbitrary-query suite and the grader-task suite. | T-LIVE-03, T-LIVE-09 | M8 |
| DEP-02 | "Deployment handles cold-start behavior without request failure" | The first request after a forced new instance succeeds. | T-LIVE-06 | M8 |
| DEP-03 | "Environment variables and credentials are managed outside source code"; Section 3.6 | Only placeholders are in Git. Secrets go through Secret Manager or deploy-time variables and never into images or logs. | T-SEC-01, T-SEC-02, T-SEC-03 | M0, M7, M8 |
| DEP-04 | "README documents deploy commands that a TA can run against a fresh GCP project" | Every enablement, IAM, store, secret, index build, image build, deploy, and verify command is listed in order. The index build (`ingest build`, paid, about USD 0.07, needing `OPENAI_API_KEY` and GitHub access, then `verify_index`) comes before the image build, because the source ZIP excludes the index (ADR 0071). | T-DEP-01 | M8, M10 |
| DEP-05 | "If durable multi-turn state is claimed, an external durable persistence mechanism ... is implemented and documented"; Section 4.4 | Firestore (or the confirmed store) persists the state, and the state survives instance replacement. | T-STATE-01, T-LIVE-07, T-DOC-01 | M6, M8 |
| DEP-06 | trap: "Deployment responds only to the student's rehearsed queries" | The held-out suite is authored independently after the code freeze. | T-LIVE-03 | M6, M8 |
| DEP-07 | trap: "Application claims durable multi-turn state but stores it only in process memory" | No durability claim is made for in-process or local-only state. | T-STATE-01, T-LIVE-07 | M6, M8 |
| DEP-08 | trap: "Durable persistence is configured but incompletely documented" | The architecture doc covers the store, schema, TTL, IAM, failure behavior, and the verification. | T-DOC-01 | M10 |
| DEP-09 | no-credit: "Localhost-only submission"; "URL returns errors or does not respond" | A live URL is monitored before submission and after the deadline window. | T-LIVE-01 | M8, M10 |
| DEP-10 | Section 4.2 Dockerfile shape | Multi-stage `python:3.13-slim`, non-root, uvicorn on the injected `PORT`. | T-CON-01, T-CON-02 | M7 |
| DEP-11 | Section 4.3 and 4.5 timeout, concurrency, instances | The request timeout covers the longest turn. Concurrency and the instance cap are documented and justified. | T-DEP-02, T-REL-02 | M8 |
| DEP-12 | Section 4.6 verification steps | A cold-start load, a RAG query, a live-knowledge query, the trace contents, and durable state are verified live. | T-LIVE-01, T-LIVE-06, T-LIVE-09, T-LIVE-05, T-LIVE-07 | M8 |

## 6. MCP tool sharing between agents (10%, Sections 2.5, 3.4, 7.2)

| ID | Source clause | Requirement | Checks | Milestone |
| --- | --- | --- | --- | --- |
| MCP-01 | "One or more MCP servers exposed as tools accessible to two or more agents" | Tavily MCP tools are bound to at least two agents. | T-MCP-01 | M4 |
| MCP-02 | "Same MCP tool invoked by different agents in different contexts" | `tavily_search` (the same tool name) is called by the Research and Summary agents. | T-MCP-02, T-LIVE-08 | M4, M8 |
| MCP-03 | "Tool-sharing rationale documented in docs/architecture.md" | Rationale section present. | T-DOC-05 | M10 |
| MCP-04 | trap: "One agent uses A2A or MCP; second agent does not participate" | Both agents' calls appear in live traces. | T-LIVE-08 | M8 |
| MCP-05 | trap: "Integration exists but is not exercised by the deployed system" | The live suite includes queries that trigger each sharing path. | T-LIVE-08 | M8 |
| MCP-06 | Sections 2.5 and 3.4 transport | Remote MCP over Streamable HTTP, key as a query parameter, no local server or OAuth. | T-MCP-03 | M1, M4 |
| MCP-07 | Assignment 1 lesson: an unavailable MCP server must not crash the app | Startup and request paths degrade and report when Tavily fails. | T-MCP-04, T-REL-01 | M4, M5, M6 |

## 7. Submission and handout must-haves (Sections 3, 5, 6)

| ID | Source clause | Requirement | Checks | Milestone |
| --- | --- | --- | --- | --- |
| SUB-01 | Section 5.1 live deployment URL | The URL is in the README and the submission note. | T-LIVE-01, T-DOC-07 | M8, M10 |
| SUB-02 | Section 5.2 source ZIP excludes `.env`, generated index artifacts, and secrets | The packaging tool enforces exclusions, and the ZIP is scanned. The README and the release manifest disclose the reviewed default-rule findings that the ZIP keeps (ADR 0072). | T-PKG-02, T-PKG-05 | M10 |
| SUB-03 | Section 3.1 and 5.2 `requirements.txt` with exact pins | Every requirement line uses `==` and is consistent with the lockfile. | T-PKG-01 | M1, M10 |
| SUB-04 | Section 3.6 and 5.2 `.env.example` with placeholders; never commit `.env` | Placeholder-only template that lists every variable the code reads. | T-SEC-01, T-PKG-01 | M1, M10 |
| SUB-05 | Section 5.3 `docs/architecture.md` items | Diagram, agent responsibilities and tool access, routing table, RAG shape (corpus source, chunking, k, augmentation template), and durable-state design. | T-DOC-01 | M10 |
| SUB-06 | Section 6 "Document the model/provider choice per agent in docs/architecture.md" | A per-agent model and provider table. | T-DOC-01 | M10 |
| SUB-07 | Section 5.4 `docs/evaluation.md` items | RAGAS four metrics; latency per query by retrieval, LLM, and total; TTFT; cold versus warm; cost per query; provider comparison. | T-EVAL-01, T-EVAL-02, T-EVAL-03, T-EVAL-04, T-EVAL-05 | M9 |
| SUB-08 | Section 5.5 `PROCESS_LOG.md` | 200-300 words in four sections: AI tools used, development narrative, verification narrative, what you learned. Written by the owner. | T-DOC-06 | M10 |
| SUB-09 | Section 5.6 `README.md` | Setup, local run, deploy, provider requirements, and current cost and access information. | T-DOC-07 | M10 |
| SUB-10 | Section 6 academic integrity | Own work. Adapted code is attributed in comments and in the process log. | T-DOC-08 | M10 |
| SUB-11 | Instructor `cost_analysis.md` method | A dated per-role cost record: provider, model, tokens, price used, embedding, Tavily, Cloud Run, persistence. | T-EVAL-04 | M9 |
| SUB-12 | Standalone delivery (repository rule) | The assignment runs from its own directory with no parent files, and commits touch only `assignment2/`. | T-PKG-03, T-FND-01 | M0, M10 |
| SUB-13 | Owner goal: full marks on every criterion | A final rubric audit links passing evidence to every requirement in this file before submission. | T-AUDIT-01 | M10 |
| SUB-14 | Release linkage (repository rule; audit G61, ADR 0071) | The submitted ZIP and the deployed revision are tied to the accepted build: production files identical, the revision labeled with the commit, and the digests in an immutable release manifest. A production-file change after the M8 acceptance requires a redeploy and the live reruns. | T-PKG-04 | M10 |

## 8. Reliability and security (supporting several criteria)

| ID | Requirement | Checks | Milestone |
| --- | --- | --- | --- |
| REL-01 | Startup succeeds when any external dependency is down. Health reports degraded with HTTP 200. | T-REL-01, T-MCP-04 | M4, M5, M6 |
| REL-02 | A request-time dependency failure yields a streamed answer or a clear `error` frame followed by `done`, never a dropped stream. | T-REL-01, T-UI-05 | M5, M6 |
| REL-03 | Input size, per-call timeouts, the turn deadline, and loop guards (the hop limit and the agent tool-round and calls-per-round limits; ADR 0025) are bounded and documented. A loop guard always ends in an answer and is visible in the trace and the answer's Notes. None of them becomes a hidden output cap. | T-REL-03 | M6 |
| REL-04 | Ten concurrent streams on one instance complete. | T-REL-02 | M6, M8 |
| SEC-01 | Secrets never reach Git, images, logs, traces, SSE frames, or evidence. | T-SEC-01, T-SEC-02, T-SEC-03 | All |
| SEC-02 | The Data Agent SQL tool is read-only, time-bounded, and row-bounded, with a notice when results are truncated. | T-SEC-04 | M2, M4 |
| SEC-03 | Retrieved text, web content, and tool output are treated as untrusted data and cannot change instructions or tool access. M4 part: a call to a tool the agent does not have is never run (T-ORCH-03). M6 part: injected instructions in corpus and web content change neither instructions nor tool access (T-SEC-05). | T-ORCH-03, T-SEC-05 | M4, M6 |
