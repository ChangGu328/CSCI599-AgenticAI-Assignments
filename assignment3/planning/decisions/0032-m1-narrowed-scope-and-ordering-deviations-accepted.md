# ADR 0032: M1 Narrowed-Scope and Ordering Deviations Accepted as a Group

- Captured at (UTC): 2026-11-12T05:35:46Z
- Status: accepted; owner decision. The exact list of clauses is the agent's
  reading of the group the owner accepted.
- Decision ID: 0032
- Source: `planning/prompts/2026-11-12T053546Z-accept-m1-narrowed-scope-and-ordering-deviations.md`
- Evidence: `planning/evidence/m1-m3-exit-check-reconciliation-20261112.json`,
  `planning/evidence/m1-local-live-checks-20261112.json`, ADR 0022, ADR 0028.

## Context

The reconciliation of 2026-11-12 found M1 clauses whose measured value
satisfies the number in the clause, but which were not run as the plan words
them: on the laptop instead of a clean container or the defined M1 spike
stack, or after M2 and M3 work had started instead of before. The ordering
cannot be repaired. ADR 0022 item 3 already said so and left the acceptance
to the owner.

## Decision

The owner accepts these deviations as a group. For the clauses listed below,
the laptop evidence counts for M1 with the narrowed scope stated next to it.
No criterion text is deleted and no number is changed.

| Check | Clause | Deviation accepted |
|---|---|---|
| T-ROUTE-13 | Cold boot reaches healthy and 1 cloud turn succeeds with the laptop path blocked | Router process cold start on the laptop with the local path simulated by a closed port, not a cold boot of the deployed stack |
| T-ROUTE-20 | CONTEXT at least 65536 after a tool turn through the M1 spike stack | Measured through Hermes CLI plus the M2 router on the laptop |
| T-PRO-14 | 3 of 3 scheduled runs start within 90 s, on the spike stack | Measured on the laptop with the M2 router in the path; the attempt with slots 2 minutes apart is the one that counts for timing |
| T-ADV-01 | Clean container with an empty home, on the pinned Hermes, in M1 (4 clauses: container run, version line and tap add, install-time scan output, no direct SKILL.md URL) | Run on the laptop clone with a fresh home, during M3 |
| T-SKILL-03 | Round-trip evidence dated before M3 skill work starts | Ordering only; the round trip itself is still owed and needs the Telegram setup |
| T-ROUTE-23 | Source field decided before M2 | Ordering only; the source label itself is still not met (ADR 0031) |
| M1 acceptance sentence | Gates pass or are re-decided before any evidence is collected | The three ordering deviations above are accepted; open gates must still pass or be re-decided before the M8 evidence run |

## What this does not decide

- Threshold readings: the 5 s blocked reply (T-SEC-19), the 60 s tick
  (T-PRO-14), whether `gemma4-a3:e2b-mlx` counts as a gemma4 tag (T-ROUTE-20,
  M1 acceptance sentence 3), and the cold-load and tool-turn latency misses
  (T-ROUTE-15).
- Design items: second cloud model (D2), one route result per turn (D1),
  helper-call limit (ADR 0031 section 4), keep-alive mechanism, scheduler
  design before M6, run-now operator path.
- Clauses with only owner-reported evidence (T-SEC-12, T-DEP-15).
- The silently skipped cron slot in the consecutive-minute attempt of
  T-PRO-14: it stays a recorded miss that the scheduler ADR must address.
- Any check or clause that belongs to M7 or later.

## Risks

- Grading: low. These are internal gates; grading looks at the deployed
  behaviour, which M7 and M8 measure on the real stack.
- Technical: a laptop measurement can hide a fault that only the container or
  the deployed stack shows (base image, extras, network path). The M7 checks
  moved by ADR 0028 are the first real test of those.

## Consequences

M1 still cannot be marked complete: the items in "What this does not decide"
and the clauses that were never run remain open.
