# ADR 0023: Assignment 4 Accepts No Late Submission and Has No Grace Period

- Captured at (UTC): 2026-11-20T06:34:35Z
- Status: accepted. Owner statement of a course rule.
- Milestone: M0 (check T-GATE-01); applies to M12.
- Source: [owner's message](../prompts/2026-11-20T063413Z-owner-states-no-late-submission-no-grace.md); ADR 0011; ADR 0019.

## Context

ADR 0011 asked the owner for the due date, the time, the time zone, the late
rule and any course document newer than the handout. ADR 0019 recorded the due
time, 2026-12-10 23:59 PT. The late rule was not stated then. The M0
acceptance of 2026-11-20 treated the due time as hard on the agent's own
assumption and recorded check T-GATE-01 as passed; the pre-merge review of
pull request 68 found that premature, and M0 was reopened.

## Decision

Assignment 4 accepts no late submission and has no grace period, as the owner
stated. The due time 2026-12-10 23:59 PT, 2026-12-11T07:59Z, is a hard limit:
after it nothing can be uploaded or replaced.

## Alternatives

Not applicable: this is a rule of the course, not a design choice. The plan's
earlier working assumption, a hard due time, has the same effect; what changes
is that it now rests on the owner's statement.

## Consequences

- Schedule: the upload stays planned for 2026-12-09 23:59 PT, one day before the
  due time (ADR 0019, submission checklist Section 7). The download and digest
  checks after the upload must finish before the due time; a defect found after
  it cannot be repaired.
- Grading risk: a missing or broken upload at the due time cannot be corrected
  by a late resubmission, so the verification after the upload is a hard gate
  that runs at once.
- Technical risk: none from this record; the schedule consequence above is its
  only effect on the plan.
- Still open: whether the course has published any document after the handout,
  which plan Section 14 lists before the M0 exit; the agent has asked again.
