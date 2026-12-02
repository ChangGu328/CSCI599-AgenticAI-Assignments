# The Task to Fix the Loss of Case Work Between Segments

- Captured at (UTC): 2026-12-01T20:42:31Z
- Source: the M6 session, which started this session with a written task and
  later reported the merge of pull/81; the coordinating session, which
  assigned the decision number. Not typed by the owner in this session.
- Capture mode: summary in English of English messages of other sessions.
- Capture note: the task, the number and the report of the merge arrived
  between 2026-12-01T09:16Z and this clock reading; nothing was edited before
  the merge was confirmed in the repository.
- Milestone: M4 (a fix of merged work, found by the audit of the merge of M4
  and M6).
- Requirements and checks: T-PLAN-01, T-PLAN-11, T-PLAN-14, T-HITL-13.
- Authority: relayed; a peer's report is not the owner's word in this session.
- Working branch: `a4/casework-continuation` from `7332be91`.

## Translated request

As relayed: start after pull/81 is merged, from `origin/main`, on a fresh
branch. `CaseWork` in `src/desk/agent/services.py` lives in the memory of one
run segment. When a segment dies between two steps of a plan, the tick or a
re-sent resume continues the thread from its checkpoint with an empty
`CaseWork`: the terms, the established order and the read receipts of the
earlier steps are gone while the plan counts them as done. Reproduced by
raising once in `AgentDispatcher.run` before `load_receipts`: dev-022
proposes pay_in_full 712595 instead of pay_in_part 711483, dev-044 proposes
271728 instead of 263576, and dev-064 (died before compute_payable) parks
with budget_exhausted. A segment that continues a plan re-establishes what its
completed steps established, or fails closed; it never proposes from a part
of the terms. ADR 0083, 0084, 0086 and 0090 stay in force. Done means: tests
that fail before the fix for each case, the M4 and M6 tests and the offline
checks pass, the M6 crash drill passes on Compose in a project and ports of
its own with no model call, a decision record with an assigned number, small
commits. Push, pull request and merge only on the owner's word. No paid call.
The coordinating session assigned ADR 0064, and 0065 only if a second record
is needed. It repeated that a change of the M3 shared types, of the state
schema or of the trace schema needs the owner.

## Agent interpretation

- The fix stays in M4's and the graph's code and in tests. It changes no
  shared type and no schema.
- The defect is a class, not three cases: every boundary between two
  checkpoints of a plan is in scope.

Not granted: a push, a pull request, a merge, a paid model call, a cloud
action, or a change of another assignment or of the workflow file.
