# ADR 0024: No Course Document Is Newer Than the Handout

- Captured at (UTC): 2026-11-20T06:37:57Z
- Status: accepted. Owner statement of a fact about the course.
- Milestone: M0 (check T-GATE-01); applies to every milestone exit.
- Source: [owner's reply](../prompts/2026-11-20T063755Z-owner-states-no-newer-course-document.md); ADR 0011; ADR 0019;
  ADR 0023.

## Context

ADR 0011 asked the owner for the due date, the time, the time zone, the late
rule and any course document newer than the handout; plan Section 14 lists
these before the M0 exit. ADR 0019 recorded the due time and ADR 0023 the late
rule. Whether the course had published anything after the handout was still
unanswered.

## Decision

No course document newer than the Assignment 4 handout exists, as the owner
stated. The instructor documents stay the handout and the sample
Capability-to-Code Map, identified by digest in M0, together with the
process-log template that the owner quoted (ADR 0021).

## Alternatives

Not applicable: this is a statement of fact by the owner, not a design choice.

## Consequences

- Grading risk: the requirement register rests on the handout and the sample map
  only. If a newer course document appears, the register is checked against it
  before the next milestone exit, and any new requirement gets a check.
- Technical risk: none from this record.
- With ADR 0019 and ADR 0023 the first row of plan Section 14 is answered, which
  check T-GATE-01 needs.
