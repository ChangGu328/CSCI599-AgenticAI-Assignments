# ADR 0063: The Follow-ups of M3 and the Evidence of a Failed Verification

- Captured at (UTC): 2026-11-30T22:29:21Z
- Status: accepted; agent decision under the owner's adopted suggestions of 2026-11-30. The owner can change the assignments below.
- Milestone: M4; T-PLAN-08 and T-PLAN-12; carried items for M10 and M12.
- Source: the notes of `planning/evidence/m3-acceptance-report-20261125.json` and the first paid pass of M4 (`planning/evidence/m4-exit-pass-21b28de4-failed-20261130.json`).

## Context

M3's acceptance report names three follow-ups: versioned migrations of a kept database, the thin agent's plan diversity, and the zero tokens left in the process-log skeleton of T-LOG-12. Separately, the first paid development pass of M4 failed T-PLAN-08: 1 of 94 replan entries read a mismatch that verify had recorded with an empty list of evidence identifiers (dev-086). The verify node asked for the records of a step under the plan version in force, but the step was frozen and had run under an earlier version.

## Decision

1. Versioned migrations of a kept database go to M10 (deployment hardening), before the release candidate is deployed over a kept database. M4 adds no shared schema.
2. The process-log budget goes to M12, where the log is written. The skeleton is not a deliverable.
3. Plan diversity is judged by T-PLAN-12 alone; its report at the exit build is the disposition.
4. A mismatch that verify records names the trace record of the failed verification first, then the records of the step, looked up along the frozen prefix to the version that ran the step. The scorer is unchanged: it counts an empty list as a missing identifier, the stricter reading of the row.
5. The whole paid development pass is run again on the corrected build. The failed pass is kept as evidence and none of its rows is combined with the second.

## Alternatives

Read "non-null" literally, so that an empty list passes: it would accept a mismatch that points at nothing. Keep the five rows that passed on the first build and rerun only T-PLAN-08: the rows are defined on one run of one build.

## Consequences

Grading risk: none of the thresholds moved; a second run of a model-driven check is not the first, and both are on record. Technical risk: after a restart in the middle of a segment the in-memory records of an earlier step may be gone; the record of the failed verification is always present, so the list is not empty.
