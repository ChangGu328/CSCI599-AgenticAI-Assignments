# Full Marks Over Deadline; Reject Deadline-Driven Changes

- Captured at (UTC): 2026-10-25T10:06:55.485746+00:00
- Source: project owner, current conversation user request.
- Capture mode: faithful English translation from Chinese.
- Relevant milestone: M0 gate; affects M1-M10 and the process rules.
- Authority: explicit user instruction.
- Working branch: `a2/m0-planning` at `1f70cc3` (uncommitted M0 records on top).

## Translated request

"There is no need to consider the deadline. Make sure to get 100% full marks.
Exclude deadline considerations, and therefore do not adopt the simplifications
and process modifications that were made to meet the deadline."

## Agent interpretation

- Rejected:
  - D12, the walking-skeleton deploy proposed to de-risk the deadline;
  - D13, process compression: one ADR per milestone, a single live-only held-out
    run, and the reduced M6 exit checks.
  The milestone definitions and exit checks stay unchanged.
- Withdrawn: D14 (grace days) and the time-boxed schedule in the implementation
  plan, Section 7. The guidance to "protect criteria by weight" and "trim polish"
  is removed because it traded work against time.
- Kept: the due date (D9) as a recorded fact, without driving scope, process, or
  check selection.
- Restored: D8, the throwaway Cloud Run SSE spike in M1. It predates the
  deadline discussion and was recommended for technical risk, not for time. It
  remains accepted by non-objection and is reconfirmed before the first cloud
  action.
- Agent observation, not a decision: the full process may not finish by the
  recorded due time. Per this instruction, that is not a reason to cut scope.
  Progress will be reported against milestones without hiding unfinished checks.
