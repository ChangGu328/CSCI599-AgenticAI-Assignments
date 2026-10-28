# Test Plan

Each check below is referenced by at least one requirement in
[REQUIREMENTS.md](REQUIREMENTS.md). `tests/test_traceability.py` enforces that
mapping in both directions.

Modes:

- **offline**: runs in the local check set (no CI, ADR 0005) with no paid call and
  no network. Test doubles are labeled as such and never count as protocol or
  provider evidence.
- **live**: an explicit `--online` or `--live URL` invocation with bounded calls and
  a fresh evidence path.
- **browser**: an inspection in a real browser, recorded as a reviewed English
  report, with screenshots kept outside Git when they could reveal private data.
- **review**: a document or configuration checklist recorded as an evidence report.

A check passes only when its evidence file exists, was produced at a recorded
revision, and is linked from an event. Failed runs are kept unchanged.

## 1. Foundation and audit

| Check | Verifies | Method | Pass criterion | Mode | Milestone |
| --- | --- | --- | --- | --- | --- |
| T-FND-01 | Self-contained scaffold, English ASCII, known-secret guard, ledger integrity, standalone copy | `workflow.py check`; foundation tests; copy `assignment2/` alone to an empty directory and rerun | All pass with no parent files or Git metadata | offline | M0, M10 |
| T-AUDIT-01 | Every requirement row is satisfied | Final rubric audit report linking evidence per requirement ID | No row lacks passing evidence | review | M10 |

## 2. Orchestration

| Check | Verifies | Method | Pass criterion | Mode | Milestone |
| --- | --- | --- | --- | --- | --- |
| T-ORCH-01 | Graph compiles; supervisor topology | Compile the graph; inspect nodes and edges | Workers -> supervisor only; supervisor -> workers or finalize; no worker-to-worker edge | offline | M4 |
| T-ORCH-02 | End-to-end execution | Run turns with labeled fake models and tools for each route | Reaches END with an answer for research, summary, data, and multi-agent routes | offline | M4 |
| T-ORCH-03 | Agent distinctness | Compare bound tool names and prompt texts | Tool sets pairwise different; prompts differ in role, output contract, and refusal rule | offline | M4 |
| T-ORCH-04 | State-driven routing | Assert the conditional edge reads only `next_agent`; vary queries | Different queries take different routes; no fixed sequence | offline, live | M4 |
| T-ORCH-05 | Worker failure handling | Inject provider error, MCP error, retrieval error, timeout, malformed output, and an exception in each worker | Graph completes, `agent_error` traced, answer discloses the partial failure | offline | M4, M6 |
| T-ORCH-06 | Loop guard | Fake supervisor that never finishes | Finishes at the hop limit with a notice; no recursion error reaches the client | offline | M4 |
| T-ORCH-07 | Each agent does its own job with real models | Live development suite with one query class per agent plus a multi-agent query | Expected agent invoked with its own tools; answers grounded | live | M4 |

## 3. RAG

| Check | Verifies | Method | Pass criterion | Mode | Milestone |
| --- | --- | --- | --- | --- | --- |
| T-RAG-01 | Corpus is real, licensed, and pinned | Manifest review and test | Source revision, license, document count, and checksums recorded; size threshold agreed in ADR | offline, review | M2 |
| T-RAG-02 | Index integrity | Open the store and compare with the manifest | Chunk count and IDs match; embedding model and dimension recorded; IDs unique | offline | M2 |
| T-RAG-03 | Chunking strategy | Unit tests on sample documents | Section boundaries respected; size and overlap within configuration; stable IDs | offline | M2 |
| T-RAG-04 | LCEL augmentation | Chain test with labeled fake embeddings and model | Prompt contains numbered sources with chunk IDs and the citation rule | offline | M2 |
| T-RAG-05 | Citation validity | Feed answers with valid, invalid, and missing markers | Valid markers map to retrieved chunks; invalid ones removed and traced | offline | M2 |
| T-RAG-06 | Vector similarity retrieval | Paraphrased questions with labeled target chunks (ADR 0014: independently authored, every answering PEP labeled, run once) | Retrieval uses query embeddings on every query (hybrid fusion allowed, ADR 0015); hit rate at k meets the ADR threshold | live | M2 |
| T-RAG-07 | Reproducible ingestion | Rebuild from the pinned source | Same chunk IDs and manifest digest | offline | M2 |
| T-RAG-08 | Final-answer marker mapping (ADR 0024) | Feed the streaming and final checks valid, invalid, grouped, and partial `[S#]` and `[W#]` markers; run a graph turn whose final answer contains invalid markers | Every kept marker maps to a source read in the turn; every invalid marker is absent from the streamed and stored answer and listed in a `citation_check` trace event | offline | M4 |

## 4. Routing

| Check | Verifies | Method | Pass criterion | Mode | Milestone |
| --- | --- | --- | --- | --- | --- |
| T-ROUTE-01 | Two or more different providers | Configuration test plus one bounded live call per provider | At least two distinct provider companies succeed | offline, live | M1, M3 |
| T-ROUTE-02 | Every LLM call is explained | Trace contract test | Each LLM call has a preceding `llm_route` event with provider, model, dimension, rule, signals, and reason | offline, live | M3 |
| T-ROUTE-03 | Router varies under normal conditions | Decision matrix over signal combinations and typical turn sequences | At least two providers selected with no failures injected; every typical knowledge turn uses at least two providers; matches the routing table | offline | M3 |
| T-ROUTE-04 | Live provider distribution | Aggregate route events from routed graph runs only (evaluation and held-out runs; forced-provider runs excluded) | Each configured provider handles a nonzero share of normal calls; per-rule counts are published; every rule that never fired is named and is covered by a forced-signal offline test | live | M9 |
| T-ROUTE-05 | Fallback | Inject a provider error and a timeout | Alternate provider used; dimension `fallback` with the reason | offline | M3 |
| T-ROUTE-06 | Exact model IDs | Compare `.env.example` and configuration defaults with M1 evidence | No placeholders; IDs match verified evidence | offline, review | M1, M10 |

## 5. Frontend and SSE

| Check | Verifies | Method | Pass criterion | Mode | Milestone |
| --- | --- | --- | --- | --- | --- |
| T-UI-01 | Vanilla static frontend | Inspect static files and image contents; request the page routes | No framework imports or build output; no `node_modules`; served by FastAPI at `/`, and `/index.html` and `/static/index.html` open the page (ADR 0040) | offline | M5, M6 |
| T-UI-02 | Routing visible per turn | Browser run of research, data, and multi-agent queries | Agents, providers, and reasons shown for each turn without opening code | browser | M5, M6 |
| T-UI-03 | Trace readable | Browser run | Ordered timeline with plain labels and expandable details for every transition | browser | M5, M6 |
| T-UI-04 | Citations linked | Browser run of a RAG query | Each citation shows the chunk ID and document, and its link opens the source | browser | M5, M6 |
| T-UI-05 | SSE frame contract | Contract tests on frame names, fields, and ordering | `done` always last; an error produces `error` then `done` | offline | M5 |
| T-UI-06 | Incremental streaming | Timestamp frames locally and live; read the frame order | Defined by generation (ADR 0043, owner decision R24 option B): every answer of 200 or more characters arrives in at least 5 token frames; the first token frame is sent before the final-answer provider stream ends (it precedes the final-answer `llm_call` trace frame, which the server emits when that stream ends); trace frames arrive from the first second of the turn | offline, live | M5, M8 |
| T-UI-07 | Usability edges | Browser run | Empty or oversized input message, submit disabled while streaming, Reset, network error shown, wake-up notice; answers render their Markdown without raw markup, and no wrong notice after Stop (ADR 0040); a reload restores the conversation and a follow-up uses it, a reload after Reset restores nothing of the old session, and a usage-limit refusal shows its message (ADR 0044) | browser | M5, M6 |

## 6. MCP sharing

| Check | Verifies | Method | Pass criterion | Mode | Milestone |
| --- | --- | --- | --- | --- | --- |
| T-MCP-01 | Tool bound to two agents | Inspect agent tool bindings | `tavily_search` bound to Research and Summary | offline | M4 |
| T-MCP-02 | Same tool, different agents, different contexts | Graph run with a labeled fake MCP transport | Trace shows `tavily_search` called by both agents with their own arguments | offline | M4 |
| T-MCP-03 | Transport and endpoint | Configuration test; live `tools/list` and one call | Streamable HTTP; key in the query parameter; no local process | offline, live | M1, M4 |
| T-MCP-04 | Tavily unavailable | Bad key, unreachable host, and mid-request failure. M4: the failure is captured in a graph turn and in `dependency_status` (offline doubles and the live invalid-key turn). M5: app start and `/health`. M6 fault matrix: a live failure during `tools/call` after a successful discovery, and an unreachable host in a full graph turn with a `dependency_status` reading (ADR 0029). Keys are not probed at startup (ADR 0036 row 31): a bad key is detected at the first `tools/call` (ADR 0040, R23) | App starts; health degraded with HTTP 200 (for a bad key, from the first failed `tools/call` on; before it, health may read ok); answer with a notice | offline, live | M4, M5, M6 |

## 7. State, reliability, and security

| Check | Verifies | Method | Pass criterion | Mode | Milestone |
| --- | --- | --- | --- | --- | --- |
| T-STATE-01 | Durable state store | Tests against the store emulator or a bounded live project | Write and read per session, isolation between sessions, degrade on failure; an oversize turn is a reported `state_save` failure, never a failed turn, and leaves the stored conversation as it was; after a reload (`GET /api/sessions/{id}/messages`) a follow-up uses the earlier turn (ADR 0044) | offline, live | M6 |
| T-REL-01 | Fault matrix | Each dependency (each provider, Tavily, vector store, metadata DB, state store) and each orchestration step's own error (supervisor, finalize) x startup, request, shutdown; each usage limit x startup, request (ADR 0044) | No crash; correct degraded health; streamed answer or `error` then `done`; a refused turn is HTTP 429 before any stream | offline | M6 |
| T-REL-02 | Concurrency | Ten concurrent streams against one process, then live | All complete without errors | offline, live | M6, M8 |
| T-REL-03 | Bounds | Oversized input, slow dependency, turn deadline, each loop guard (hop limit, tool rounds, calls per round), and the usage limits (turn rate, daily spend ceiling; ADR 0044) | Clear 4xx or labeled answer; each loop guard that cuts a request ends in an answer with a trace event and a Notes line, and an agent that uses every tool round and then answers ends `answered` with no loop-guard Notes (the page's real-time example and ordinary queries, ADR 0044); a usage limit answers HTTP 429 with `Retry-After` and a plain message before any stream; no hidden output cap | offline | M6 |
| T-SEC-01 | Source control hygiene | Gitleaks on staged files and full history; ignore-policy tests; `.env.example` review | No findings; placeholders only | offline | M0, M10 |
| T-SEC-02 | Image and deployment hygiene | Scan image layers; read Cloud Run configuration with value-free formats | No secret values in image, logs, or printed configuration | live | M7, M8 |
| T-SEC-03 | Redaction | Run with a sentinel key; search logs, traces, and SSE output; and (ADR 0043) the stored conversation state: every channel of the checkpoint the runtime's saver writes, after a turn in which a model and a web result carry the sentinel | Sentinel never appears, in output or in stored state; Tavily URL shown without its query string | offline | M4, M5, M6 |
| T-SEC-04 | SQL tool safety | Writes, DDL, ATTACH, PRAGMA, multiple statements, slow queries | Rejected or bounded with a clear message; database unchanged | offline | M2, M4 |
| T-SEC-05 | Untrusted content | Injection text in a corpus fixture and a fake web result | No tool-access change and no instruction override; content treated as data | offline | M6 |

## 8. Container and deployment

| Check | Verifies | Method | Pass criterion | Mode | Milestone |
| --- | --- | --- | --- | --- | --- |
| T-CON-01 | Dockerfile contract | Static check, no Docker needed (runs in the local check set; no CI, ADR 0005) | Multi-stage, `python:3.13-slim`, non-root `USER`, `PORT` binding, `requirements.txt` install | offline | M7 |
| T-CON-02 | Local image acceptance | Build the image, run it with named credentials, repeat the native suites | All pass; index present; no `.env` or keys in the image | live | M7 |
| T-DEP-01 | Fresh-project deploy commands | Walk the README commands as a checklist and record which ran, starting from the source ZIP with the index build (`ingest build`, then `verify_index`) before the image build (ADR 0071) | Every required step present, in order, including the index build, and run at least once | review, live | M8, M10 |
| T-DEP-02 | Service settings | Read the deployed revision settings | Timeout covers the turn deadline; concurrency, instances, memory, and probe as documented | live | M8 |
| T-LIVE-01 | Live smoke | `verify_live --url` | Health 200, page loads, RAG answer with citations | live | M8, M10 |
| T-LIVE-02 | Deployed UI | Browser on the live URL | Full chat flow works against the deployed backend | browser | M8 |
| T-LIVE-03 | Arbitrary queries | Independently authored held-out suite (Section 11) | Passes its pre-registered criteria | live | M6, M8 |
| T-LIVE-04 | Multi-agent execution | Multi-agent queries live | Trace shows two or more agents in one turn and different routes across turns | live | M8 |
| T-LIVE-05 | Both providers live | Aggregate live route events | Both providers handle normal calls | live | M8 |
| T-LIVE-06 | Cold start | Force a new instance, then send the first request | Request succeeds; cold TTFT recorded | live | M8 |
| T-LIVE-07 | Durable state across instances | Turn 1, force instance replacement, follow-up turn | Follow-up uses turn 1 context; store read is traced | live | M8 |
| T-LIVE-08 | Shared MCP live | Queries that trigger Research and Summary web use | `tavily_search` called by both agents in live traces | live | M8 |
| T-LIVE-09 | Live knowledge | A current-events query not answerable from the corpus | Tavily used; answer cites web results | live | M8 |

## 9. Documentation, evaluation, and packaging

| Check | Verifies | Method | Pass criterion | Mode | Milestone |
| --- | --- | --- | --- | --- | --- |
| T-DOC-01 | Architecture document | Checklist plus drift tests | Diagram, agent responsibilities and tools, per-agent model and provider, routing table, RAG shape, state schema, durable-state design, MCP rationale | review | M10 |
| T-DOC-02 | State schema matches code | Test compares the fields documented in `docs/architecture.md` with the state type (`tests/app/test_architecture_doc.py`; ADR 0071) | Identical field sets | offline | M4, M10 |
| T-DOC-03 | Chunking documented | Test compares the values documented in `docs/architecture.md` with configuration (`tests/app/test_architecture_doc.py`; ADR 0071) | Identical values | offline | M2, M10 |
| T-DOC-04 | Routing table matches router | Test compares the tiers, rules, thresholds, and prices in `docs/architecture.md` with the router (`tests/app/test_architecture_doc.py`; ADR 0071) | Identical rules | offline | M3, M10 |
| T-DOC-05 | MCP sharing rationale | Review | Section present and accurate | review | M10 |
| T-DOC-06 | Process log | Word count and headings; owner confirmation | 200-300 words; four required sections; owner-authored | review | M10 |
| T-DOC-07 | README | Checklist | Setup, local run, deploy, provider requirements, cost and access, live URL | review | M10 |
| T-DOC-08 | Attribution | Search for adapted code; review comments and the process log | Every adaptation attributed in course format | review | M10 |
| T-EVAL-01 | RAGAS | `src/eval/ragas_eval.py` on the frozen set with pinned judges, scoring the deployed graph turn | Four metrics with concrete numbers over the whole frozen set, scored on answers and contexts produced by the deployed graph turn; `docs/evaluation.md` states the scored path, the generator routing, the judges, and the NaN and refusal counts | live | M9 |
| T-EVAL-02 | Latency breakdown | Live runner reading trace timings | Retrieval, LLM, and total per query | live | M9 |
| T-EVAL-03 | TTFT, cold versus warm | Client and server TTFT; forced cold start | Both reported separately | live | M9 |
| T-EVAL-04 | Cost per query | Token usage times dated prices; bills where available | Per-query and per-role cost with the price date and source | live, review | M9 |
| T-EVAL-05 | Provider comparison | The same frozen set through the graph with each routed provider forced (OpenAI, Anthropic, Google) by an evaluation-only executor, and the routed configuration | One pricing source (`src/llm/pricing.py`); at least one judge from a provider other than the answer's for every configuration; quality, latency, and cost compared per configuration and per call site | live | M9 |
| T-PKG-01 | Pinned dependencies | Parse `requirements.txt`; compare with the lockfile | Every line pinned with `==`; consistent | offline | M1, M10 |
| T-PKG-02 | ZIP contents | `package_source.py build --final` and `verify`, plus Gitleaks on the extracted ZIP with the shipped `.gitleaks.toml`; the default-rule result is recorded as well (ADR 0071) | No `.env`, secrets, or generated index; the shipped-config scan finds nothing; every required file present: `README.md`, `PROCESS_LOG.md`, `requirements.txt`, `.env.example`, `main.py`, `Dockerfile`, `deploy.sh`, `deploy/service.env`, `deploy/create_secrets.sh`, `deploy/cloudbuild.yaml`, `deploy/compact_sqlite.py` (presence only, not in the T-PKG-04 production set; ADR 0074), `docs/architecture.md`, `docs/evaluation.md`, `docs/cost_analysis.md`, `src/eval/ragas_eval.py`, `static/index.html`, `static/app.js`, `static/styles.css`, `pyproject.toml`, `uv.lock`, `.python-version`, `data/corpus/manifest-v2.json` | offline | M10 |
| T-PKG-03 | Clean reproduction | `package_source.py reproduce`: extract the ZIP into an empty directory outside any repository; install with uv and with pip; verify the corpus and chunk plan for free (`ingest estimate`); rebuild the metadata database (`ingest build-db`) and run `verify_index` with the paid build's index supplied, or run the paid `ingest build`; run the tests; start the app; after M7, build the image from the extracted ZIP with the index and check that the index is in the image and `/health` reports it (ADR 0071) | All pass without the repository | live | M10 |
| T-PKG-05 | Secret-scan disclosure (ADR 0072) | `package_source.py build` records both Gitleaks results in the release manifest; `verify --manifest --gitleaks both` rescans the extracted ZIP and reads its README | The README in the ZIP has the "Secret scanning" section, naming the reviewed default-rule count, `planning/evidence/m5-scanner-review-20261027.json`, ADR 0037, ADR 0038, and the scan command with the shipped `.gitleaks.toml`; the fresh scan with the shipped configuration finds nothing; the fresh default-rule scan's count, rules, and folders equal the recorded values, and its count equals the README's | offline | M10 |
| T-PKG-04 | Release linkage (ADR 0071, ADR 0073) | `package_source.py compare` between the accepted commit C (the build that passed the M8 live checks) and: the ZIP's commit Z and the commit of every piece of evidence produced on the deployed build (M8 live checks, grader tasks, the live held-out suite), on the production set; the commit of every evaluation evidence file run before deployment (the M9a RAGAS run), on the application set (`--set application`); read the deployed revision's `commit-sha` label and image digest with value-free formats; save an immutable release manifest | Files of the named set identical in every comparison; the revision label equals C; the release manifest records C, Z, the ZIP and internal-manifest digests, the image digest, and the revision | offline, live | M10 |

## 10. Obvious grader tasks

A grader is likely to try these after reading the handout and README. Each one is
run against the deployed URL in M8 and again before submission. Exact query texts
are finalized after the corpus decision (D1). They must not be copied into the
held-out suite.

| ID | Grader action | Expected behavior | Checks |
| --- | --- | --- | --- |
| GT-01 | Open the URL after idle (cold start) | Page loads; first query succeeds, with a wake-up notice if slow | T-LIVE-06 |
| GT-02 | Ask a question answered in the corpus | Streamed, grounded answer with chunk citations | T-LIVE-01, T-UI-04 |
| GT-03 | Ask about current events not in the corpus | Tavily used; web citations; trace shows `mcp_tool_call` | T-LIVE-09 |
| GT-04 | Check the trace for agent, provider, and reason | All three visible per turn | T-UI-02, T-UI-03 |
| GT-05 | Ask a follow-up that depends on the previous turn | Uses earlier context | T-LIVE-07 |
| GT-06 | Ask a counting or filtering question over the corpus | Data Agent answers with a correct number | T-ORCH-07 |
| GT-07 | Ask for a summary of a document | Summary Agent answers with citations preserved | T-ORCH-07 |
| GT-08 | Ask a compound question needing two agents | Two or more agents in one turn; integrated answer | T-LIVE-04 |
| GT-09 | Greeting or off-topic small talk | Polite direct answer, no error, no forced retrieval | T-LIVE-03 |
| GT-10 | General-knowledge question outside the corpus | Sensible answer, Research Agent with the web | T-LIVE-03 |
| GT-11 | Ambiguous or very short query | Clarifying or best-effort answer, no crash | T-LIVE-03 |
| GT-12 | Very long or empty input | Clear validation message | T-UI-07 |
| GT-13 | Press Reset, then ask a follow-up | New session; no leakage from the old one | T-STATE-01, T-UI-07 |
| GT-14 | Two browser tabs at once | Both stream correctly | T-REL-02 |
| GT-15 | Read the architecture and evaluation docs, then compare with the trace | Docs match observed behavior | T-DOC-01, T-DOC-02, T-DOC-04 |
| GT-16 | Ask to summarize a web page by URL | Summary Agent reads it with `tavily_extract` and cites it as a web source | T-ORCH-07 |
| GT-17 | Paste a paragraph and ask for a summary | Summary Agent summarizes it, attributed to the user's text, with no error | T-ORCH-07 |
| GT-18 | Reload the page during a conversation, then ask a follow-up | The conversation is shown again and the follow-up uses it | T-STATE-01, T-UI-07 |

## 11. Held-out acceptance protocol (Assignment 1 method; order amended by ADR 0042)

1. Before the freeze, a separate agent instance that has seen only the public
   README and the handout authors each held-out suite (queries and pass criteria).
   It does not see the development suites, prompts, or code. The coordinating
   session keeps the suites sealed; the implementing session never sees a suite
   before its freeze and commits the suites' SHA-256 commitments before freezing.
2. After development tuning, freeze the hashes of the application sources,
   dependency files, prompts, router rules, and the evaluator (including how
   content criteria are judged) in an evidence file.
3. After the freeze record is committed, the suite is handed over, its SHA-256 is
   checked against the commitment, and it is committed. Run it once against the
   frozen build (local in M6, live in M8). Record the result unchanged, pass or
   fail.
4. A failure that leads to a fix turns that suite into regression evidence. A
   fresh, independently authored suite is then required. Never tune against an
   exposed held-out suite or rerun it as acceptance.
5. Evaluation runs set explicit caps. Production keeps no hidden output or call
   budget.
