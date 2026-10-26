# ADR 0016: Disable RAGAS Usage Analytics Everywhere RAGAS Runs

- Captured at (UTC): 2026-10-26T02:36:47.962574+00:00
- Status: accepted by explicit owner decision ("Fix it in M2 before merging").
- Relevant milestone: M2 delivery. Requirement SEC-01 (no unnecessary data to
  third parties).
- Source: [owner decisions](../prompts/2026-10-26T023647Z-ship-m2-and-fix-ragas-analytics.md).
- Extends M2 ownership (ADR 0013) to `scripts/compatibility.py`, only for this
  opt-out and its test.

## Context

The installed ragas 0.4.3 `ragas/_analytics.py` sends usage events (event
type, provider, model name, request counts, an anonymous user ID) with
`requests.post` to `https://t.explodinggradients.com`. It skips them only when
`do_not_track()` is true, and that function returns
`os.environ.get("RAGAS_DO_NOT_TRACK", "False").lower() == "true"`. The result
is cached with `lru_cache`, so the variable must be set before RAGAS first
evaluates it.

M1's `scripts/compatibility.py` imports RAGAS inside its probes without
setting it, so its RAGAS probes most likely sent such events.
`src/eval/ragas_eval.py` already set the variable, but it overwrote any value
a user had chosen.

## Decision

1. Both RAGAS entry points, `scripts/compatibility.py` and
   `src/eval/ragas_eval.py`, run
   `os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")` at module import.
   That is before any RAGAS import in that module, since RAGAS is imported
   only inside functions there. An explicit user setting is kept.
2. `tests/app/test_rag_analytics_opt_out.py` fails if either file loses the
   opt-out. It checks two things:
   - statically, the `setdefault` call appears before the first RAGAS import;
   - in clean subprocesses, importing the module leaves analytics disabled
     (`ragas._analytics.do_not_track()` is true), and an explicit
     `RAGAS_DO_NOT_TRACK=false` is not overridden.
3. The dependency guard still confines RAGAS imports to `src/eval/` and
   `scripts/compatibility.py`, so these are the only places that need it.

## Consequences

- No RAGAS analytics leave this project from any recorded run, unless a user
  explicitly opts back in.
- RAGAS events sent by the M1 probes cannot be recalled. This record documents
  them.
