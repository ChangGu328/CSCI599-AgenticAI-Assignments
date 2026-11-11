# ADR 0019: Essential Checks Only; Schedule Has Priority

- Captured at (UTC): 2026-11-11T10:56:06Z
- Status: accepted. Owner-confirmed direction; the concrete list is an agent
  proposal under it.
- Relevant milestone: M1-M10.
- Source: [owner instruction](../prompts/2026-11-11T105606Z-start-m1-provisional-restart-lighter-checks.md).
- Decision ID: D19.

## Context

M0 used several rounds of independent adversarial review. The owner asked to
drop repeated adversarial checks, keep the most necessary checks and
verification, and give priority to the schedule (due 2026-11-17).

## Decision

Kept for every milestone:

1. The CI workflow on the exact pull-request head.
2. The automated tests and the numeric gate of each check that the milestone
   introduces, run once with real results recorded.
3. The live checks that only a real run can prove (local model, Tailscale, cloud
   model, deployed instance), run once per milestone that needs them.
4. Secret scanning before every push, prompt and decision records, and the
   event ledger.
5. One final rubric audit and one held-out grader-task run on the deployed
   frozen build (M8, M10).

Dropped or reduced:

1. Multi-round adversarial review of plans and documents; one coordinator
   review replaces it.
2. Repetition counts in spike gates may be reduced where a smaller sample
   already decides the design question; the evidence states the actual count
   and the planned count.
3. Re-running passed checks after record-only commits.

## Consequences

- Grading risk: fewer independent reviews means a defect is more likely to
  reach the deployed build. The A1 deductions came from untested grader tasks,
  so the held-out grader tasks and the fault drills on the deployed build are
  kept.
- Technical risk: reduced spike samples can miss intermittent failures; the
  48-hour window and its soak remain the backstop.
- TEST_PLAN pass criteria are unchanged in the files; any reduced sample is
  disclosed in the evidence of that check, never reported as the planned count.
