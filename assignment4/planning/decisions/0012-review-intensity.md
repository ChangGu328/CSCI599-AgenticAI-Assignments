# ADR 0012: Review Intensity

- Captured at (UTC): 2026-11-19T07:28:17Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: open; awaits the owner. The agent states what it did for M0 and what
  it proposes for later milestones.
- Milestone: M0; applies to every later milestone.
- Source: [start request](../prompts/2026-11-19T070919Z-start-a4-read-handout-plan-first.md);
  the owner's project notes on Assignment 3.

## Context

According to the owner's project notes, during Assignment 2 the owner asked for
the full process regardless of time, and during Assignment 3, after the
planning milestone had taken several review rounds, the owner asked to keep
only the essential checks and to give priority to progress. That instruction
was given for Assignment 3. The start request for Assignment 4 asks for full
marks, code quality and traceability and says nothing about review rounds.

## Decision

Done for M0: the handout was extracted by two independent readers plus a third
reader looking only for traps, every quote was compared with the handout text
by a script, current facts about the protocol, the frameworks, the model routes
and the evaluation tools were read from primary sources, the application
concept came from several independent proposals scored by a model-generated
panel, and four reviewers read the package (record
`planning/evidence/m0-package-review-20261119.json`). This paragraph was
completed after the capture time above: the fact file and the panel record are
stamped 2026-11-19T07:59:11Z and the review followed the same day.

Proposed for later milestones:

1. One independent review per milestone, by a reviewer that has not seen the
   implementation discussion, before the milestone is marked complete.
2. Each check runs once per head commit. A check is repeated only when the code
   it covers changed.
3. Two gates keep a wider review because a miss there costs the most marks: the
   design gate before any application code (originality, tutorial distance,
   claim list) and the release gate (the deliverables graded from the grader's
   seat, with only the handout and the deliverables in view).
4. Live checks, the evaluation runs and the attack suite are never replaced by a
   review.

## Alternatives

- Several adversarial rounds for every milestone: thorough, slow, and the
  process earns no marks by itself.
- No independent review: rejected. According to the owner's project notes the
  Assignment 1 losses came from literal readings, which a second reader could
  have questioned.

## Consequences

- Grading risk: fewer rounds raise the chance that a literal-reading problem
  survives to the release gate, where it costs more to fix. The two wide gates
  are placed where that risk is highest.
- Technical risk: none beyond the above.
