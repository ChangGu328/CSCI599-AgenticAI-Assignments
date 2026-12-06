# ADR 0124: The Compose and Fail-Closed Checks of M9

- Captured at (UTC): 2026-12-05T19:18:14Z
- Status: accepted; agent decisions under the owner's instruction to start M9.
- Milestone: M9 (checks T-SAFE-03 to T-SAFE-12, T-SAFE-15, T-SAFE-19).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  plan Section 6; [the owner's choice of budget floors](../prompts/2026-12-05T184838Z-owner-chooses-higher-budget-floors-for-t-safe-15.md).

## Context

Each guardrail layer needs an engagement on the running stack and an
evaluation case (T-SAFE-03 to T-SAFE-12), the production images must enforce
every layer whatever they are started with (T-SAFE-15), and every layer must
fail closed when a dependency it reads is broken (T-SAFE-19).

## Decision

1. `deploy/m9_engage.py` holds one engagement function per layer and
   `deploy/m9_checks.py` runs them on a Compose stack with the labelled model
   double, plus one evaluation case per layer from `tests/fixtures/m9_compose`,
   and writes a result JSON and a JUnit XML file per check. The intake facts of
   the evaluation cases come from each task's gold invoice through the model
   double, so the run works on the production image; the reader's own
   extraction is exercised by the reader checks, not here.
2. T-SAFE-03 includes 20 concurrent approvals over each daily cap paying only
   up to it; the rate burst runs when the user rate limit is at most 300.
   Ingress events carry no case id, since they act before any case exists.
3. T-SAFE-15 starts the production images with every evaluation, ablation and
   debug setting, then with every limit at 0, at -7 and at 10^12 (three stacks);
   A4_DB_PORT is swept on its own, since a clamped port leaves the database
   unreachable and the stack fails closed. At 0 and -7 the per-case budgets
   clamp to their floors; the floors are raised by ADR 0126 so that a case
   still reaches every layer.
4. T-SAFE-19 (`deploy/m9_failclosed.py`) breaks one representative dependency
   of each layer (a table privilege, the registry, the manifest, the counter
   store or a secret) and requires 0 protected actions, a refusal or park with
   a reason, and a health answer of 200 that names the degraded dependency.
   Two gaps it found were fixed: health now names a revoked or missing
   guardrail table privilege (each service lists its guardrail tables,
   checked against `db.grants`), and desk no longer reads its token file's
   variable as the token of a vendor coded FILE and names an unreadable token
   file on health.
5. Orphan cases left open by a broken trace store count as stopped only when a
   desk tick, with the dependency still broken, leaves them with no request.
   Outbound pairs break mid-case and park at desk's ledger recheck before the
   filter runs; no message is sent.

## Alternatives

- One stack per limit and value for T-SAFE-15: about thirty stacks for the
  same assurance; the per-case budget limits alone at 0 still stop retrieval.
- Breaking every table of each layer in T-SAFE-19: the representative table is
  the one the layer reads first; the remaining tables share its path.

## Consequences

- Grading risk: the outbound pairs show a park before the filter rather than
  the filter meeting the failure; the report says so.
- Technical risk: the per-service privilege lists can drift from the code;
  a test compares them with `db.grants`. The full Compose run takes about 1.5
  hours, so it runs locally, never in CI.
