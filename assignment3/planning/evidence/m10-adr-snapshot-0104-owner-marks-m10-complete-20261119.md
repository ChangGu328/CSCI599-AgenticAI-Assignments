# ADR 0104: The Owner Marks M10 Complete with Carried Clauses

- Captured at (UTC): 2026-11-19T04:22:00Z (clock reading before writing).
- Status: accepted. Owner decision
  (`planning/prompts/2026-11-19T041803Z-owner-marks-m10-complete-and-asks-for-the-final-zip.md`).
- Relevant milestone: M10.
- Source: the prompt record above; the exit checks are judged in
  `planning/evidence/m10-acceptance-20261119.json`.
- Decision ID: ADR-0104.

## Context

M10 has three exit statements and 36 exit checks (`planning/MILESTONES.md`).
The final rubric audit (`planning/evidence/m10-rubric-audit-20261118.json`)
left rows that are partly met or not run, and several checks are owner steps
that follow the upload (the upload itself, credential rotation, keeping the
agent unchanged until regrades close). The code and the deployment are frozen,
so none of the open rows can be closed by a change to the agent.

## Decision

M10 is marked complete with carried clauses, as M7 and M9 were. Every exit
check keeps its text and pass criterion; the acceptance record lists each one
with its state (pass, partly met, not run, exception or owner) and its
evidence. A carried clause is not a passed clause.

## Alternatives

- Keep M10 pending until every row passes. Not possible on the frozen build,
  and the owner declared the assignment finished.
- Mark M10 complete without listing the open checks. Rejected: the record must
  keep what was not met.

## Consequences

- Grading risk: none from the mark itself; graders judge the deliverables, and
  the open rows are disclosed in the README, the security audit and ADRs 0100
  to 0103.
- Technical risk: none; the mark changes the ledger and the status view only.
- The owner steps after the upload stay owner steps: keep the agent running
  and unchanged until regrades close, then rotate the credentials.
