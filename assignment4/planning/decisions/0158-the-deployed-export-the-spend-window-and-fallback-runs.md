# ADR 0158: The Deployed Export, the Spend Window and Fallback Runs

- Captured at (UTC): 2026-12-06T06:48:37Z
- Status: accepted; agent decisions inside the dress rehearsal the owner
  approved, before the release-candidate tag.
- Milestone: M10 (checks T-GATE-54, T-OBJ-06); M11 (the reporting rules the
  rehearsal shares with the result of record).
- Source: [the owner's approval of the release-candidate cloud runs](../prompts/2026-12-06T051927Z-owner-approves-the-generator-output-rule-and-the-rc-cloud-runs.md)
  (a 5 USD list-price cap on all model spend);
  [ADR 0153](0153-the-harness-reaches-no-src-module.md) (the harness reaches
  no src module); [ADR 0181](0181-the-analysis-plan-of-the-result-of-record.md)
  item 13 (the infrastructure-failure rule).

## Context

The dress rehearsal runs the evaluation harness against the deployed
pre-release candidate. Three things are missing for that. First, the harness
scores the state snapshot of each case, and the deployed database is reachable
only from a Cloud Run job. Second, the 5 USD cap covers every model call:
desk's, gate's, the scheduler pickups' (run ids pickup-<uuid>) and the vendor
agents' calls, which counterparty writes to telemetry.vendor_agent_events, not
to telemetry.model_calls. A guard that counts only rows carrying the run id
undercounts the spend. Third, ADR 0181 item 13 asks that a run completed on
the fallback route be counted as a fallback run. The report tables had no
source for that count: metrics.TaskRun.fallback was never set.

## Decision

1. `deploy/db_report.py snapshots --task ID:SHA256` (at most 20 tasks) runs the
   single exporter, evals/oracles/export.py, as eval_ro inside the migration
   job. It prints one line per task with the snapshot as a JSON string and its
   SHA-256. build_context.MIGRATE_EVAL_MODULES stages that exporter and its two
   package files into the migrate image, and no other evals module. The
   harness reads the line back from Cloud Logging and scores it unchanged.
2. `deploy/db_report.py usage --run ID --since UTC` reports, per case, model
   calls, tokens, cost, tool calls and fallback answers. It also reports a
   window over every model call since the moment: rows of
   telemetry.model_calls and the model_call rows of
   telemetry.vendor_agent_events, broken down by source, writer role and
   run-id class (runs, pickup, null, other). It prints ids and numbers only.
3. The deployed spend guard counts the window total as spent. Before each
   group of uploads it refuses when the window total plus the remaining tasks
   times the dearest per-case window cost so far would pass the ceiling. Before
   any cost is known, it uses 0.05 USD per task of the next group instead. It
   stops for good when the window cannot be read, holds a call without a
   readable cost, or its total falls. The default ceiling is 3.00 USD, which
   leaves 2 USD of the cap for the other paid steps. A higher ceiling must be
   passed explicitly, and the run exits with status 3 on a stop.
4. The window starts 120 seconds before the harness's clock reads the first
   upload, so a Cloud SQL clock that runs behind the harness still counts every
   call of the run. The window may count a little more, never less.
5. The usage report's `fallback_answers` counts a case's model calls that the
   fallback route answered (payload route fallback and outcome ok). The report
   tables mark a run with one or more as a fallback run, so the failure-kind
   table carries `fallback_runs` per pass. Such a run is scored on its outcome.
   A run ended by an infrastructure failure parks with its reason and counts as
   a failure of its task by kind. metrics refuses a second row of a task in
   one pass, so no run is repeated.

## Alternatives

- Export through a local connection: the deployed database has no public path,
  and adding one would change the deployment (as in ADR 0156).
- Guard on the run id's own rows only: cheaper queries, but pickups and the
  vendor agents' calls would pass the cap unseen.
- A fallback flag read from desk's trace panel: it shows steps, not the route
  of each model call, and the harness would need a second read per case.
- A ceiling of 5.00 USD: no margin for the drills, the RC deploy checks and the
  re-runs the fix rule allows.

## Consequences

- Grading risk: low. The rehearsal's figures follow the reporting rules of
  ADR 0181, including fallback runs, and its spend stays inside the owner's cap
  with the stop recorded in the result.
- Technical risk: medium until the rehearsal runs. The exporter in the migrate
  image, the Cloud Logging read-back and the usage queries are covered by fakes
  only. The window's estimate of the next group is a projection: one case
  dearer than any earlier one can pass the ceiling by at most that case's cost.
  These are list prices from the services' meters, not a provider bill.
