# Milestones

Stable definitions live in `milestones.json`. State comes only from milestone
events, and `STATUS.md` is generated. A milestone is complete only when every exit
check listed here passes with linked evidence. Each milestone starts on a fresh
branch from current `origin/main`. The branch names below are suggestions.

Rubric points are the criterion weights a milestone mainly carries. M10 re-audits
everything.

| ID | Milestone | Rubric points carried | Depends on |
| --- | --- | --- | --- |
| M0 | Foundation, rubric-mapped plan, and traceability | enables all | - |
| M1 | Compatibility baseline and locked dependencies | de-risks all | M0 |
| M2 | RAG pipeline with chunk-level citations | RAG 20 | M1 |
| M3 | Multi-provider LLM layer and inspectable router | Routing 15 | M1 |
| M4 | Supervisor graph, specialized agents, shared MCP tools | Orchestration 25, MCP 10 | M2, M3 |
| M5 | FastAPI SSE API and vanilla frontend | Frontend 15 | M4 |
| M6 | Durable state, resilience, and behavior acceptance | Orchestration, Deployment | M5 |
| M7 | Containerization and local image verification | Deployment | M6 |
| M8 | Cloud Run deployment and live verification | Deployment 15, live proof for all | M7 |
| M9 | Evaluation report | RAG (RAGAS), Routing (exercised) | M8; part M9a only the M6 freeze (ADR 0060) |
| M10 | Documentation, rubric audit, and final submission | all documentation clauses | M9 |

## M0 Foundation, rubric-mapped plan, and traceability

- Branch: `a2/m0-planning`.
- Requirements: DEP-03 (placeholders only in Git), SUB-12 (standalone delivery).
- Deliverables: `AGENTS.md`, the planning package (this file, the implementation
  plan, requirements, test plan, decisions, prompts), the workflow utility, ignore
  rules, an assignment-local Gitleaks configuration, ported foundation tests, and
  `tests/test_traceability.py`.
- Exit checks: T-FND-01, T-SEC-01. The traceability test passes: every
  requirement has a check, every check is defined, referenced, and scheduled, and
  every milestone ID exists.
- Owner gates: confirm or amend ADR 0002 decisions D1-D11. Approve or decline the
  root-level CI workflow and root README/AGENTS.md updates (D7).

## M1 Compatibility baseline and locked dependencies

- Branch: `a2/m1-compatibility`.
- Requirements: ROUTE-01, ROUTE-08, MCP-06, SUB-03, SUB-04.
- Deliverables: `pyproject.toml`, lockfile, exported `requirements.txt` with exact
  pins, `.env.example`, a typed settings skeleton, and bounded probe scripts.
- Exit checks: T-ROUTE-01 (one live call per provider with exact model IDs),
  T-ROUTE-06, T-MCP-03 (Tavily `tools/list` and one call), T-PKG-01. Recorded
  probes cover:
  RAGAS and LangChain compatibility on Python 3.13; the vector store opening a
  persisted index; LangGraph streaming of custom events and tokens; the durable
  state option (D3); and the optional Cloud Run SSE spike (D8).

## M2 RAG pipeline with chunk-level citations

- Branch: `a2/m2-rag-pipeline`.
- Requirements: RAG-01 to RAG-04, RAG-06 to RAG-09, SEC-02.
- Deliverables: corpus fetch and manifest, `src/rag/ingest.py`, chunking,
  `src/rag/retriever.py`, an LCEL chain, citation post-check, the metadata SQLite
  builder, the read-only SQL tool, and an ADR fixing chunking values, `k`, and the
  corpus size threshold.
- Exit checks: T-RAG-01 to T-RAG-07, T-SEC-04, T-DOC-03, and a RAGAS dry run on
  five questions that proves the evaluation path works (not the final numbers).

## M3 Multi-provider LLM layer and inspectable router

- Branch: `a2/m3-llm-router`. It can run in parallel with M2 because the files
  do not overlap.
- Requirements: ROUTE-01 to ROUTE-04, ROUTE-06, ROUTE-09.
- Deliverables: provider adapters with streaming and usage capture, the rule
  table, the router, the fallback and circuit state, `llm_route` events, and the
  pricing table with its date and source.
- Exit checks: T-ROUTE-01, T-ROUTE-02, T-ROUTE-03, T-ROUTE-05, T-DOC-04.

## M4 Supervisor graph, specialized agents, shared MCP tools

- Branch: `a2/m4-supervisor-agents`.
- Requirements: ORCH-01 to ORCH-09, MCP-01, MCP-02, MCP-06, MCP-07, REL-01,
  SEC-02 (the SQL tool as bound to the Data Agent), SEC-03 (M4 part: a call to a
  tool the agent does not have is never run), RAG-10 (added by owner decision,
  ADR 0024).
- Deliverables: state schema, supervisor node with structured routing output,
  three workers with their own tools and prompts, the finalize step, the Tavily
  MCP client, failure capture, the hop limit, and trace events.
- Exit checks: T-ORCH-01 to T-ORCH-07, T-MCP-01, T-MCP-02, T-MCP-03, T-MCP-04
  (graph and dependency-status level; ADR 0029), T-SEC-03, T-SEC-04 (the SQL tool
  as bound to the Data Agent), T-DOC-02, T-RAG-08 (ADR 0024).

## M5 FastAPI SSE API and vanilla frontend

- Branch: `a2/m5-sse-frontend`.
- Requirements: UI-01 to UI-06, UI-08, UI-09, REL-02; supporting (ADR 0034)
  REL-01, MCP-07, SEC-01, ORCH-04, ROUTE-02, ROUTE-05, RAG-04.
- Deliverables: `main.py`, `POST /api/chat`, `GET /health`, and the static
  `index.html`, `app.js`, and `styles.css`. Built from the instructor's frontend
  prompt, then reviewed and tested.
- Exit checks: T-UI-01 to T-UI-07 (browser checks in the built-in browser),
  T-SEC-03 for SSE frames (ADR 0025; M4 covers logs, trace events, and stream items),
  and T-MCP-04 for app start and `/health` with Tavily unavailable (ADR 0029).

## M6 Durable state, resilience, and behavior acceptance

- Branch: `a2/m6-state-acceptance`.
- Requirements: DEP-05, DEP-06, DEP-07, ORCH-05, MCP-07, REL-01 to REL-04,
  SEC-03, and for the M5 page findings (ADR 0040) UI-02, UI-03, UI-04, UI-06,
  UI-08, UI-09.
- Deliverables: the durable state store and its degrade path, the fault matrix,
  the freeze record, and the independently authored held-out suite; the fixes of
  the M5 page findings (R13 to R16, R25 to R29, ADR 0040); and a recorded
  disposition for every carried M4 and M5 input (ADR 0040).
- Exit checks: T-STATE-01, T-ORCH-05 and T-MCP-04 (repeated inside the full fault
  matrix; for T-MCP-04 this includes a live failure during `tools/call` after a
  successful discovery and an unreachable host in a full graph turn with a
  `dependency_status` reading, ADR 0029), T-REL-01, T-REL-02, T-REL-03, T-SEC-05, T-LIVE-03 (local run of the
  held-out suite), and the obvious grader tasks GT-01 to GT-15 run locally. After the
  page fixes (ADR 0040): T-UI-01 (the `/index.html` route) and T-UI-02, T-UI-03,
  T-UI-04, T-UI-07, rerun in the built-in browser over labeled doubles and in the
  page part of the live run. T-SEC-03 for the stored conversation state (ADR 0043).

## M7 Containerization and local image verification

- Branch: `a2/m7-container`.
- Requirements: DEP-03 (image part), DEP-10, UI-08, SEC-01.
- Deliverables: `Dockerfile`, `.dockerignore`, `.gcloudignore`, and container
  checks in the verifier.
- Exit checks: T-CON-01, T-CON-02, T-SEC-02 (image part).

## M8 Cloud Run deployment and live verification

- Branch: `a2/m8-cloud-run`.
- Requirements: DEP-01 to DEP-07, DEP-09, DEP-11, DEP-12, UI-05, UI-07, ORCH-01,
  ORCH-08, ORCH-10, ROUTE-07, MCP-02, MCP-04, MCP-05, REL-04, SUB-01.
- Deliverables: `deploy.sh`, `scripts/verify_live.py`, the deployment ADR, and live
  evidence. Cloud actions need explicit owner approval at the time. `deploy.sh`
  builds from one commit, records the image digest, and labels the revision
  `commit-sha=<commit>` (ADR 0071).
- Exit checks: T-DEP-01, T-DEP-02, T-LIVE-01 to T-LIVE-09, T-REL-02 (live),
  T-SEC-02, T-UI-06 (live), and GT-01 to GT-15 against the live URL.
- Rule after acceptance (ADR 0071): the commit whose image passes these checks is the
  accepted commit C. Any later change to a production file (the set that
  `scripts/package_source.py compare` checks) means a redeploy, a rerun of
  T-LIVE-01 to T-LIVE-09 and GT-01 to GT-15 against the new revision, and a fresh,
  independently authored held-out suite; the new commit becomes C.

## M9 Evaluation report

- Branch: `a2/m9-evaluation`.
- Requirements: RAG-05, ROUTE-04, ROUTE-07, SUB-07, SUB-11.
- Two parts (ADR 0060). M9 completes only when both pass, and only after M8.
  - Part M9a starts after the M6 freeze and does not wait for M7 or M8: the
    independently authored frozen RAGAS set with reference answers, the
    graph-path runner in `src/eval/`, one scored RAGAS run and the per-provider
    comparison on the frozen build, and the RAGAS and comparison sections of
    `docs/evaluation.md`. It carries T-EVAL-01, T-EVAL-05, and the
    evaluation-run part of T-ROUTE-04.
  - Part M9b runs after M8: the latency and cost runners against the live URL,
    the latency and cost sections of `docs/evaluation.md`, and
    `docs/cost_analysis.md` following the instructor's measurement method. It
    carries T-EVAL-02, T-EVAL-03, T-EVAL-04, and T-ROUTE-04 over the live
    held-out runs.
- Deliverables: `src/eval/ragas_eval.py`, latency and cost runners, a frozen
  RAGAS set with reference answers, `docs/evaluation.md`, and
  `docs/cost_analysis.md` following the instructor's measurement method.
- Exit checks: T-EVAL-01 to T-EVAL-05, T-ROUTE-04.

## M10 Documentation, rubric audit, and final submission

- Branch: `a2/m10-submission`.
- Requirements: ORCH-06, RAG-02, ROUTE-03, ROUTE-08, MCP-03, DEP-04, DEP-08,
  DEP-09, SUB-01 to SUB-06, SUB-08 to SUB-10, SUB-12 to SUB-14.
- Deliverables: `docs/architecture.md`, `README.md`, the owner's `PROCESS_LOG.md`,
  the final rubric audit, the source ZIP, and the release manifest that ties the ZIP
  and the deployed revision to the accepted commit (ADR 0071).
- Exit checks: T-DOC-01 to T-DOC-08, T-DEP-01 (final README commands),
  T-ROUTE-06 (final model IDs), T-PKG-01, T-PKG-02, T-PKG-03, T-PKG-04, T-PKG-05,
  T-SEC-01, T-FND-01, T-AUDIT-01, and a final live health check (T-LIVE-01) on the day of
  submission.
