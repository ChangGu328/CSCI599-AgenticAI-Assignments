# Codex Handoff: Assignment 2, M4 to M10

- Prepared (UTC): 2026-10-26T02:54:27Z by Claude Code (Claude Opus 5.5), the
  coordinating agent for M0-M3.
- Decision: [ADR 0023](decisions/0023-development-handoff-to-codex.md). Source:
  [owner request](prompts/2026-10-26T025427Z-handoff-to-codex.md).
- State verified at `main` = `9836f7c` (evidence: `evidence/main-audit-20261026.json`).
- `assignment2/AGENTS.md` is binding and wins over this document on any conflict.
  This document is a snapshot; later state lives in the event ledger and the
  milestone evidence.

## 1. Roles and stop points

| Role | Responsibility |
| --- | --- |
| Codex | Implements M4-M10 in `assignment2/`, one milestone at a time, with the full evidence process |
| Owner | Decides scope and rules; approves every push, PR, merge, cloud action, and spend over USD 1 per run |
| Claude Code | Audits Codex's work afterwards (Section 8) |

Stop and ask the owner, and do not proceed, in any of these cases:

1. before any push, PR, or merge;
2. before enabling a GCP API, creating or changing a cloud resource, or deploying;
3. before any single run expected to cost more than USD 1;
4. before changing a milestone definition, an acceptance threshold, the rubric
   interpretation, or a rule in `AGENTS.md`;
5. when a check fails and the fix would change scope, or when the evidence does
   not support a claim;
6. after each milestone is committed: report what passed, where the evidence is,
   the risks, and the decisions needed. Do not start the next milestone until the
   owner says so.

## 2. Verified state

| Milestone | Status | Delivered by |
| --- | --- | --- |
| M0 Plan, traceability, workflow | complete | PR #23 (`6bd191d`) |
| M1 Locked deps, live-verified models, Firestore saver | complete | PR #25 (`9902b09`) |
| M2 RAG pipeline, hybrid retrieval, SQL tool | complete | PR #27 (`9836f7c`, head `a38ce65`) |
| M3 Multi-provider router and executor | complete | PR #26 (`42fdf94`, head `3b83b63`) |
| M4-M10 | pending | - |

Root-file PR #24 (`3adaa7e`) merged under the ADR 0006 red-CI exception.

Audit of `main` on a clean export (no `.git`, no `.env`), all passing:

- foundation unittest;
- pytest: 334 passed, 1 skipped by design;
- ruff and format: 141 files;
- strict mypy: 40 files;
- `workflow.py check`;
- dependency audit;
- offline probes: 10/10;
- Firestore saver on the emulator;
- the traceability test;
- Gitleaks: exported tree and full history.

Key facts established so far:

- **Models.** Live-verified IDs: `gpt-6-sol`, `claude-sonnet-5-5`, and
  `gemini-3.8-flash` (`thinking_level` pinned low, ADR 0022). Embeddings use
  `text-embedding-3-small` (1536 dimensions).
- **Corpus.** `python/peps` at `018ddd7`. 711 of 745 PEPs pass the license gate;
  the other 34 are kept as metadata rows only.
- **Index.** 1600/200 section-aware chunks in an embedded Chroma index, with hybrid
  retrieval: FTS5 BM25 plus vector, fused by reciprocal rank fusion (ADR 0015).
  Vector retrieval is always required.
- **Retrieval acceptance (T-RAG-06).** Section hit@5 0.853 and document hit@5 0.971,
  on an independently authored set. Vector-only scored 0.794 and 0.941.
- **Tavily Remote MCP.** Tools: `tavily_search`, `tavily_extract`, `tavily_crawl`,
  `tavily_map`, and `tavily_research`. The shared tool is `tavily_search`.
- **Router (ADR 0021, ADR 0022).**
  - Grounded and integrating answers go to OpenAI.
  - Supervisor routing and Data SQL go to Gemini, and summaries go to Anthropic.
  - A trivial no-retrieval reply stays on Gemini, with its reason shown.
  - Each provider has a circuit breaker: 3 failures, then a 30 s cooldown.
- **Durable state.** Our own `AsyncFirestoreSaver` passes the official LangGraph
  conformance suite (58/58 base tests) on the emulator, and a conversation
  continues across processes.

## 3. Read first, in this order

1. `assignment2/AGENTS.md` (binding rules).
2. `planning/IMPLEMENTATION_PLAN.md`, then `planning/MILESTONES.md` (the M4-M10
   gates).
3. `planning/REQUIREMENTS.md` and `planning/TEST_PLAN.md`. Every check ID you must
   pass is defined there, and `tests/test_traceability.py` keeps them consistent.
4. ADRs 0001-0023 in `planning/decisions/`. The most relevant: 0003 (decisions),
   0004 (full marks over deadline), 0005 (merge without CI), 0009 (Firestore
   saver), 0010 (shared GCP project), 0015 (hybrid retrieval), 0021 and 0022
   (router).
5. Completion reports in `planning/evidence/`: `m1-completion-20261025.json`,
   `m2-completion-20261025.json`, and `m3-completion-adr0022-20261025.json`.
6. `docs/sections/rag-pipeline.md` and `docs/sections/llm-routing.md`.

## 4. Owner preferences and process rules

A summary; `AGENTS.md` has the full text.

- **Language.** The owner converses in Chinese. Everything in the repository is
  English ASCII. Record Chinese prompts as labeled faithful English translations;
  never paste the Chinese text into the repository.
- **Full marks first (ADR 0004).** Never narrow scope, weaken a check, merge
  milestones, or lighten the evidence process to save time.
- **Risk at every decision.** For each design, scope, failure-handling,
  deployment, or submission decision, state the grading risk and the technical
  risk, with a recommendation. The owner decides.
- **Assignment 1 lessons.**
  - Graders read rubric clauses literally.
  - Every dependency must degrade and report in every phase; never fail fast at
    startup.
  - Never narrow a capability below what the handout describes.
  - Test the obvious grader tasks against the deployed URL
    (`planning/TEST_PLAN.md` Section 10).
- **Branches.** Create a fresh branch per milestone from `origin/main` with
  `git switch --no-track -c a2/m4-... origin/main`. Commits touch only
  `assignment2/`. Never push `main`.
- **Merging (ADR 0005).** After owner approval:
  1. run every check on a `git archive` export of the exact head;
  2. push only the milestone branch;
  3. open the PR and post the results as a PR comment;
  4. run `gh pr merge --merge --match-head-commit <head>`;
  5. fast-forward the main checkout.
  The next work unit records the merge outcome first.
- **Records.** Prompt records come before dependent work. ADRs continue from
  **0024**. Events go through `scripts/workflow.py`. Evidence files are immutable;
  add superseding records instead of editing. Keep every failed run. Take
  timestamps from the clock. Never fabricate evidence or personal narrative.
- **Independent evaluation.** Held-out and acceptance sets are written by a fresh
  agent that sees no code and no results:
  1. freeze the hashes first;
  2. run once;
  3. if it fails, stop and report; never tune against an exposed set.
  The M2 development sets in `evaluation/m2/` must not be reused for M9 or
  held-out evaluation.
- **GCP (ADR 0010).** The project `csci599-agenticai-510708` in `us-west2` is
  shared with Assignment 1.
  - Never modify `csci599-a1`, its images, or `csci599-a1-runtime`.
  - Name everything for Assignment 2 `csci599-a2...` and label it
    `app=csci599-a2`.
  - Read-only gcloud queries use `--quiet`; for example, `gcloud firestore`
    otherwise prompts to enable the API.
- **Anthropic requests.** Never send `temperature`, `top_p`, or `top_k`. Never force
  `tool_choice`; use `auto`. Structured output uses `method="json_schema"`.
- **RAGAS.** Use `bypass_temperature=True` (the gpt-6-sol judge accepts only its
  default temperature), set `RAGAS_DO_NOT_TRACK` before import, and set `bypass_n`
  in M9 so answer relevancy gets its 3 generations.

## 5. Environment

- **Repository.** `/Users/changgu/PycharmProjects/CSCI599-AgenticAI-Assignments`
  (private GitHub repo `ChangGu328/CSCI599-AgenticAI-Assignments`; `origin` uses
  SSH). There is no CI for Assignment 2 (ADR 0005).
- **Credentials.** `assignment2/.env` in the main checkout (git-ignored). It holds
  the OpenAI, Anthropic, Google, and Tavily keys and `GCP_PROJECT_ID`.
  - `Settings` reads it by default when the code runs from the main checkout. From
    another worktree, pass `--env-file <that path>` or
    `Settings(_env_file=Path(...))`.
  - Never print, copy, or commit key values.
  - The file is mode 644; `chmod 600` was suggested to the owner.
- **Toolchain.**
  - Python 3.13.15 with uv 0.12.18 (`uv sync --locked --dev`).
  - Gitleaks 8.30.1 (Homebrew).
  - gcloud 586 with the `cloud-firestore-emulator` component, and Java 21.
  - The system `python3` lacks CA certificates; use `curl` or uv for HTTPS.
- **Generated artifacts** (`chroma_index/`, `data/generated/`) are not in Git and do
  not exist in the main checkout. A built copy (256 MB plus 35 MB) is in
  `.claude/worktrees/a2-m2-rag-pipeline-4ebbef/assignment2/`. Either:
  - copy both directories into `assignment2/` and run
    `uv run --frozen python -m src.rag.verify_index --report <fresh path>` (no paid
    call); or
  - rebuild: `python -m src.rag.ingest estimate`, then `build --report <path>`.
    Embedding costs about USD 0.1; check the estimate first.
- **Claude worktrees.** Do not edit or delete anything under `.claude/worktrees/`.
  Merged branches remain locally and on `origin`; nobody has asked to delete them.
- **Network.** Codex needs network access for uv, live probes, Tavily, GitHub, and
  pip-audit. The owner configures Codex's sandbox and approvals.

### Commands (run from `assignment2/`)

```sh
python3 -m unittest discover -s tests -p "test_*.py"     # stdlib foundation tests
uv sync --locked --dev
uv run --frozen pytest -q
uv run --frozen ruff check . && uv run --frozen ruff format --check . && uv run --frozen mypy
python3 scripts/workflow.py check | status | record | run --label <x> -- <cmd> | milestone
uv run --frozen python scripts/dependency_audit.py
uv run --frozen python scripts/compatibility.py --offline        # --online --env-file <.env>
uv run --frozen python scripts/verify_firestore_saver.py         # local emulator
uv run --frozen python -m src.rag.ingest estimate | build --report <p> | build-db
uv run --frozen python -m src.rag.verify_index --report <p>
uv run --frozen python -m src.rag.retrieval_check --questions <file> --report <p>
uv run --frozen python -m src.llm.probe --offline --output <p>   # --online --env-file <.env>
uv run --frozen python -m src.eval.ragas_eval --questions <file> --report <p>
```

## 6. Integration surface for M4 and later

| Area | Module | What to use |
| --- | --- | --- |
| Settings | `src/config.py` | `Settings` (all credentials optional, empty means default), `get_settings()`, `tavily_endpoint()` (credentialed; pass only to the MCP client), `public_tavily_endpoint()` and `redact_url()` (log and trace these), `resolved_firestore_project()`, `state_backend`, `llm_*` timeouts and breaker values |
| Retrieval | `src/rag/retriever.py` | `open_retriever(...)`; `Retriever.retrieve` and `aretrieve` return `RetrievalResult` (chunks with cosine similarity, chunk IDs, hybrid or vector mode, lexical status, timings). Vector-only fallback with a notice |
| RAG chain | `src/rag/chain.py`, `src/rag/citations.py` | `build_rag_chain(retriever, model, k)` returns `RagAnswer`; `build_prompt_chain`; `check_citations`; `CitationStreamFilter` for streamed `[S#]` markers |
| Corpus facts | `src/rag/parameters.py` | Corpus commit, chunk size and overlap, `TOP_K`, collection name, `PEP_URL_TEMPLATE` |
| Data agent | `src/data/sql_tool.py`, `src/data/metadata_db.py` | `connect_readonly`, `run_query` and `arun_query` (single SELECT, read-only authorizer, time limit, row cap) return `SqlResult`, raise `SqlToolError`; `describe_schema` |
| LLM routing | `src/llm/router.py`, `rules.py`, `signals.py` | `route(call_site, signals, health)` and `reroute(...)` return `RouteDecision` (provider, model, dimension, rule ID, signals, candidates, reason), serializable as the `llm_route` trace payload. `CallSite`: `supervisor`, `data_sql`, `research_synthesis`, `summary`, `finalize`. Signal helpers: `supervisor_signals`, `data_sql_signals`, `research_signals`, `summary_signals`, `finalize_signals` |
| LLM execution | `src/llm/executor.py` | `LLMExecutor.ainvoke` / `astructured` / `astream(call_site, signals, messages, ...)`. Fallback on error, timeout, refusal, or empty or invalid output. `astream` yields `RouteEvent`, `TokenEvent`, `ResetEvent` (a fallback discarded partial tokens; the UI must clear them), and `CompletedEvent`. Raises `LLMCallFailed` when every eligible provider fails or the turn deadline is reached |
| Usage and cost | `src/llm/usage.py`, `pricing.py` | Normalized token usage, including reasoning tokens; dated prices with sources; `estimate_cost` |
| Durable state | `src/state/firestore_saver.py` | `AsyncFirestoreSaver(client, root_collection=...)`, async API only |
| Evaluation | `src/eval/ragas_eval.py` | The canonical RAGAS runner, extended in M9 |

There is no telemetry or trace module yet; M4 creates it. M2 returns timings as
data and M3 returns `RouteDecision` objects, and M4 turns both into trace events.

## 7. Next steps and open items by milestone

Gates and check IDs are in `planning/MILESTONES.md`. The items below are extra
context.

**M4: supervisor graph, specialized agents, shared MCP tools.**
- First records:
  - the prompt record of the kickoff;
  - the PR #26 and PR #27 merge outcomes (URLs, merge commits, verified heads,
    exact-head comments);
  - `milestone --id M4 --status in_progress`.
- Build a LangGraph `StateGraph` supervisor:
  - the conditional edge reads only `state.next_agent`;
  - workers return to the supervisor;
  - a hop limit ends with a graceful answer, never a recursion error.
- Build three workers with distinct tools and prompts:
  - Research: corpus retrieval, `tavily_search`, `tavily_extract`;
  - Summary: whole-document fetch, `tavily_search`;
  - Data: schema plus read-only SQL.
- MCP-02 needs the same tool name, `tavily_search`, called by both Research and
  Summary.
- Capture worker failures in state: `LLMCallFailed`, MCP errors, retrieval errors,
  and timeouts.
- Create the trace module, with events `node_start`, `node_end`, `agent_route`,
  `llm_route`, `rag_retrieval`, `mcp_tool_call`, `state_load`, `state_save`, and
  `agent_error`. Redact the Tavily URL (T-SEC-03).
- When a user asks about one of the 34 license-excluded PEPs, say it is not in the
  licensed text corpus; its header facts remain in the metadata DB.
- If the work needs files outside the M4 scope (README, AGENTS commands,
  `workflow.py` REQUIRED), say so in the plan and get the owner's approval first.

**M5: API, SSE, frontend.**
- `POST /api/chat` streams `token`, `trace`, `citation`, `error`, and `done`
  frames; `done` is always last.
- Handle `ResetEvent` (clear partial tokens).
- Show route reasons per turn, the trace timeline, and citations linked to
  `peps.python.org`.
- Use a static vanilla page with no framework and no build step.

**M6: durable state, resilience, behavior acceptance.**
- Wire `AsyncFirestoreSaver` with a degrade path: memory, a `state_unavailable`
  trace event, and degraded health.
- Bound the stored history; Firestore caps a document at 1 MiB.
- Set the turn deadline and tune timeouts.
- Run the fault matrix for every dependency in every phase.
- Run the local held-out suite, using the independent author protocol.

**M7: container.**
- A multi-stage `python:3.13-slim` image with a non-root user, binding `PORT`.
- Bake in the generated index and DB.
- `.dockerignore` and `.gcloudignore` exclude `.env` and secrets.
- Repeat the acceptance checks against the image.

**M8: Cloud Run.** Owner approval is required first for:
- enabling `firestore.googleapis.com` and `secretmanager.googleapis.com`;
- creating the Firestore database (Native mode, `us-west2`; the location is
  permanent);
- creating the runtime account `csci599-a2-runtime` with minimal roles.

`deploy.sh` must be idempotent and must refuse the name `csci599-a1`. The README
must list fresh-project commands (DEP-04).

Live checks:
- cold start;
- the grader tasks;
- the held-out suite;
- state that survives instance replacement;
- `tavily_search` used by both agents.

The D8 Cloud Run SSE spike was never run; it is optional.

**M9: evaluation report.**
- A new, independently authored RAGAS set.
- `bypass_n` set, and judge variance handled.
- TTFT, cold and warm latency, and cost per query from `src/llm/pricing.py`.
- Provider comparison and the live provider distribution (T-ROUTE-04).

**M10: documentation and submission.**
- Assemble `docs/sections/*` into `docs/architecture.md`, and retarget the drift
  tests.
- README: setup, run, deploy, providers, and cost.
- The owner writes `PROCESS_LOG.md` in their own voice. The agent supplies facts:
  AI tools used were Claude Code (Claude Opus 5.5) and Codex, with the version the
  owner reports.
- Final rubric audit, secret-free ZIP, clean reproduction, release manifest.

**Debt carried forward:**
- The README and AGENTS commands for the M2 and M3 entry points.
- `workflow.py` REQUIRED does not list the new tracked inputs.
- The root README is stale; changing it needs a separate root PR with the owner's
  approval.

## 8. What the Claude Code audit will check

Codex should make each of these easy to verify:

1. One branch and one PR per milestone. Each PR has an exact-head check comment
   and was merged with the head pinned; `main` was never pushed directly.
2. Every owner instruction has a prompt record (translated if Chinese) and an
   event. Every material decision has an ADR, numbered from 0024.
3. Each milestone has a completion report that maps every acceptance criterion and
   exit check to an evidence file, and lists failures kept, deviations, cost, and
   open items.
4. Checks were really run: through `workflow.py run` with fresh evidence paths.
   Failed runs are kept, and evidence files stay unchanged after recording
   (`workflow.py check` passes).
5. The rubric requirements in `planning/REQUIREMENTS.md` are met as written,
   especially:
   - ORCH-03/04/05 (distinct agents, state-driven routing, failure handling);
   - MCP-02 (the same tool from two agents, live);
   - ROUTE-02/04 (visible reasons, at least two providers in normal turns);
   - UI-05 (true streaming);
   - DEP-01/02/05 (arbitrary queries, cold start, durable state).
6. Held-out and acceptance suites were independently authored, frozen first, and
   run once.
7. No secrets reach Git, images, logs, traces, or evidence, and the Assignment 1
   resources are untouched.
8. Nothing outside `assignment2/` changed without a separate approved root PR.

## Appendix A: Kickoff prompt for Codex

The owner pastes this prompt into Codex as given:

```text
You are taking over development of CSCI 599 Assignment 2 in the private repository at
/Users/changgu/PycharmProjects/CSCI599-AgenticAI-Assignments (GitHub: ChangGu328/CSCI599-AgenticAI-Assignments).
Work only inside assignment2/. Claude Code built M0-M3 and will audit your work afterwards.

Before doing anything else:
1. Read assignment2/AGENTS.md (binding) and assignment2/planning/CODEX_HANDOFF.md, then every file
   listed in Section 3 of the handoff.
2. Check that the repository matches handoff Section 2 (main at 9836f7c plus the merged handoff PR).
   Report any difference to me before acting.
3. Record this prompt in assignment2/planning/prompts/ (quote it exactly; it is English) and record a
   prompt event with scripts/workflow.py, as AGENTS.md requires.

Task: continue the milestones in order, starting with M4 (supervisor graph, three specialized agents,
shared Tavily MCP tool), then M5 through M10. Each milestone must meet its full exit gate in
planning/MILESTONES.md and pass the checks in planning/TEST_PLAN.md. Use handoff Section 7 for the open
items of each milestone. Begin M4 by recording the PR #26 and PR #27 merge outcomes.

Rules (AGENTS.md has the full text; it wins on any conflict):
- Full marks take priority over the deadline (ADR 0004). Never narrow scope, weaken a check, merge
  milestones, or lighten the evidence process to save time.
- At every design, scope, failure-handling, deployment, or submission decision, tell me its grading
  risk and technical risk, with a recommendation. I decide.
- Create a fresh branch per milestone from origin/main, with no upstream to main. Commits touch only
  assignment2/. Never push main.
- Ask me before every push, PR, and merge. After I approve, follow ADR 0005: run the checks on a git
  archive export of the exact head, post the results as a PR comment, merge with
  gh pr merge --merge --match-head-commit <head>, then fast-forward the main checkout.
- Ask me before enabling any GCP API, creating any cloud resource, deploying, or running anything
  expected to cost more than USD 1. Never touch Assignment 1 resources (ADR 0010).
- Credentials are in assignment2/.env in the main checkout. Never print, copy, or commit secret
  values.
- Record observable facts only. Keep every failed run. Take timestamps from the clock. ADR numbers
  continue from 0024. Held-out and acceptance sets are authored independently, frozen first, and run
  once.
- I may write to you in Chinese. Keep everything in the repository English ASCII, and record Chinese
  instructions as labeled English translations.

After each milestone is committed, stop and report to me: what passed, the evidence paths, the risks,
and the decisions you need. Do not start the next milestone until I say so.
```
