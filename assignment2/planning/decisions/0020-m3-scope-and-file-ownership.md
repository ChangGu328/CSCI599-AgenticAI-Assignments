# ADR 0020: M3 Scope and File Ownership While M2 Runs in Parallel

- Captured at (UTC): 2026-10-25T11:28:51.905279+00:00
- Status: accepted. The parallel run is an explicit owner instruction; the file
  split was planned in M0 (MILESTONES.md, ADR 0004 consequences) and set by the
  coordinating session's brief.
- Relevant milestone: M3; requirements ROUTE-01 to ROUTE-06, ROUTE-09.
- Source: [start M3](../prompts/2026-10-25T112851Z-start-m3-llm-router.md).
- Base: `origin/main` at `9902b09564f0fcd71e2edbd1ce76d5ab8d0c5d67` (PR #25 merged).

## Context

M2 (RAG pipeline) and M3 (router) both depend only on M1, and the plan lets them
run at the same time if their files do not overlap. Two sessions write to the
same repository on two branches. Overlapping edits would create merge conflicts
or, worse, silently drop one side's work.

## Decision

1. M3 delivers the exit checks in MILESTONES.md: T-ROUTE-01 (a live call per
   provider through the router), T-ROUTE-02, T-ROUTE-03, T-ROUTE-05, and
   T-DOC-04. Scope is the provider adapters, the rule table and router, fallback
   with a per-provider circuit breaker, the serializable `llm_route` payload, and
   the dated pricing table with cost estimation.
2. M3 may create or edit only:
   - `src/llm/**`;
   - `src/config.py` and `.env.example`, always together, keeping
     `tests/app/test_settings.py` passing;
   - `tests/app/test_router_*.py` and `tests/app/test_llm_*.py`;
   - `docs/sections/llm-routing.md`;
   - new files under `planning/`, with ADR numbers 0020 to 0029 only;
   - the ROUTE, T-ROUTE, and T-DOC-04 rows in REQUIREMENTS.md and TEST_PLAN.md,
     only if needed;
   - `planning/STATUS.md`, through `workflow.py` only.
3. M3 does not edit `README.md`, `AGENTS.md`, `pyproject.toml`, `uv.lock`,
   `requirements.txt`, `scripts/**`, `security/**`, `src/rag/**`, or
   `src/data/**`. M2 owns the last two.
4. Command-line entry points live in `src` modules (`python -m src.llm.probe`),
   so the existing mypy scope (`files = ["src", ...]`) covers them without a
   `pyproject.toml` change.
5. Record names carry the milestone (`m3-...` evidence, M3-specific prompt names)
   so that the two branches add distinct files. Event files already have unique
   names.
6. There is no telemetry module yet. M3 defines the `llm_route` payload and makes
   it serializable; M4 emits the events into the graph trace.
7. If M2 merges first and `STATUS.md` conflicts, this branch syncs with main and
   regenerates the file with `workflow.py status`, never by hand.

## Alternatives

- Run M2 and M3 one after the other: no conflict risk, but it idles independent
  work that the plan already allows in parallel.
- One branch for both: mixes two milestones' evidence and violates the
  one-branch-per-milestone rule.

## Consequences and risks

- `src/config.py` is shared ground. M2 may need new settings (for example corpus
  paths). Because M3 owns that file here, M2 must ask before editing it, or the
  later merge resolves the two additions by hand. Grading risk: none directly;
  technical risk: a merge conflict in settings, caught by `test_settings.py`.
- A new dependency is out of scope for M3 because the lock files are frozen.
  If the router needs a package that is not already locked, the owner decides.
- The architecture document (`docs/architecture.md`) belongs to M10. M3 writes
  `docs/sections/llm-routing.md` as the source for its routing table, and
  T-DOC-04 checks that section against the rule table now; M10 must keep the
  architecture document's table in sync (ROUTE-03).
