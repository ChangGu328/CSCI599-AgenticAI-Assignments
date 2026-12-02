# The Owner Keeps the Graph Guard Alone

- Captured at (UTC): 2026-12-01T23:58:47Z
- Source: project owner, this session; the answer to the question which
  recovery mechanism stays, asked with the buttons "the graph guard alone" and
  "keep both".
- Capture mode: faithful English translation from Chinese.
- Capture note: the message arrived shortly before this clock reading.
- Milestone: M4 and M5 (a fix of merged work).
- Requirements and checks: T-PLAN-01, T-PLAN-11, T-RAG-04.
- Authority: explicit user instruction.
- Working branch: `a4/casework-continuation` at `f7e956be`.

## Translated request

"Only use the graph guard."

## Agent interpretation

- The guard of ADR 0064 is the one mechanism that restores what a plan's steps
  established. M5's `AgentRetriever._rebuild`, the first half of item 5 of ADR
  0075, is removed, and the one M5 test of it is replaced. The refusal of
  verify while a fetch-terms step has no standing reading, the second half of
  that item, stays.
- The comparison that the question rested on: 120 of 120 death boundaries with
  the guard, with and without that function, and 100 of 120 on main `ef9ef28a`.

Not granted: a push, a pull request, a merge, a paid model call or a cloud
action.
