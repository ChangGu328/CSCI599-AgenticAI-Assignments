# ADR 0083: A Resume After a Crash Before the Interrupt Is Applied

- Captured at (UTC): 2026-11-30T21:36:58Z
- Status: accepted. Agent decision under the owner's instruction to advance
  the feature milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z); the
  fix of a failure that the M6 crash drill found.
- Milestone: M6 (check T-HITL-07).
- Source: plan Section 5 (seam steps 1, 3 and 4); ADR 0082 item 4;
  `planning/evidence/m6-t-hitl-07-crash-attempt-52008bd9-20261130.json`.

## Context

The crash drill on the images of commit `52008bd9` killed desk after the
approval request row was committed and before the checkpoint of that step. The
request was then pending and a controller could decide it. Gate paid once, and
its resume made desk continue the thread from its last checkpoint, which took
it to the interrupt of the request that was decided already. Desk answered the
resume as done, gate marked the outbox row delivered, and nothing sent another
resume: the case stayed at waiting_approval for ever. Both trials of that
boundary that ran to their end failed; the money was right, the case was not
finalized. The drill was stopped there.

## Decision

1. `desk.segments.run_resume` resumes the thread in the same segment when
   continuing it takes it to the interrupt of the very request the resume
   names. A test that failed before the change covers it.
2. The failed attempt is kept as evidence of the failure, never as a pass.
3. Every M6 check that drives the services runs again on the fixed build, the
   restart drill and the browser checks included. The ablation (T-HITL-15) was
   running on the images of `52008bd9` when the failure was found. The fix
   changes only a resume that meets a thread which stands at no interrupt,
   which the ablation, with no crash, does not reach; both of its runs use one
   build, as its row asks, and its record names it.

## Alternatives

- Not marking the outbox row delivered until the case is finalized: gate would
  depend on the desk's end state, and a more_evidence decision never finalizes.
- Desk's tick looks for cases that wait on a decided request: a second path to
  the same effect; kept out while the first is enough.

## Consequences

- Grading risk: low. The drill did what its row is for; the failure, the fix
  and the rerun are recorded.
- Technical risk: low. The second step runs under the same case lock, and the
  node after the interrupt still routes on the decision row only.
