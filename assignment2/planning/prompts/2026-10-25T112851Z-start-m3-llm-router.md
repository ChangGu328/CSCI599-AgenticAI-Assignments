# Start Milestone M3 in Parallel With M2

- Captured at (UTC): 2026-10-25T11:28:51.905279+00:00
- Instruction given at (UTC): 2026-10-25T11:25Z, in the coordinating session
  (time as reported by that session; this work unit did not observe the
  original message).
- Source: project owner, relayed by the coordinating Claude Code session that
  started this M3 session.
- Capture mode: exact English quotation of the owner's instruction, as relayed.
  The task brief that accompanied it is the coordinating agent's text, not the
  owner's words, and is summarized below as agent interpretation.
- Relevant milestone: M3, multi-provider LLM layer and inspectable router.
- Requirements: ROUTE-01 to ROUTE-06, ROUTE-09; checks T-ROUTE-01, T-ROUTE-02,
  T-ROUTE-03, T-ROUTE-05, T-DOC-04.
- Authority: explicit owner instruction.
- Working branch: `a2/m3-llm-router` from `origin/main` at
  `9902b09564f0fcd71e2edbd1ce76d5ab8d0c5d67`, no upstream.

## Instruction

"Start M2 (RAG pipeline) and M3 (LLM router) on fresh branches, running them in
parallel with separate file ownership as planned."

## Scope interpretation (coordinating agent's brief, paraphrased)

- First records, before code: this prompt, the PR #25 merge outcome, an ADR for
  M3 scope and file ownership, the matching events, and M3 `in_progress`.
- File ownership for M3: `src/llm/**`; `src/config.py` and `.env.example`
  together; `tests/app/test_router_*.py` and `tests/app/test_llm_*.py`;
  `docs/sections/llm-routing.md`; new planning files with ADR numbers 0020 to
  0029; the ROUTE, T-ROUTE, and T-DOC-04 rows only if needed; `STATUS.md` only
  through the workflow.
- Not to be edited: `README.md`, `AGENTS.md`, `pyproject.toml`, `uv.lock`,
  `requirements.txt`, `scripts/**`, `security/**`, `src/rag/**`, `src/data/**`
  (M2 owns the last two).
- Build: provider adapters (streaming, normalized usage including reasoning or
  thinking tokens, `json_schema` structured output, no sampling parameters to
  Anthropic, Anthropic refusal treated as a failure), the ADR 0003 tiers, a pure
  rule-table router with a serializable `RouteDecision`, an execution wrapper
  with fallback and a per-provider circuit breaker, a dated and sourced pricing
  table with cost estimation, and the routing document with a drift test.
- Credentials are read from the owner's `assignment2/.env` through `Settings`;
  values are never printed, copied, or persisted.
- Paid calls authorized: a few bounded live calls through the router per tier
  and provider, plus a fallback demonstration. Stop and ask if any single run
  would cost more than USD 1.
- Push, pull request, and merge need the owner's approval at the end.
