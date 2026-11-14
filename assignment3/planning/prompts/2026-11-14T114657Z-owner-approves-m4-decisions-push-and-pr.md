# Owner approves the M4 decisions, the merge of main, the push and the pull request

- Captured at (UTC): 2026-11-14T11:46:57Z
- Source: the owner, typed in the M4 session (Chinese; reviewed English record)
- Relevant milestone: M4

## Request 1

The owner asked what still blocks the M4 completion mark and how long M4
still needs. The answer listed 32 blocking clauses in five groups: 6 CI
clauses (merge main into the branch, push, open a pull request), 6 clauses
of the T-SEC-19 run, 7 clauses partly met by earlier owner decisions,
5 unconfirmed agent proposals, and 8 other open items of which 4 need an
owner decision (ADR 0035 row 57, the T-SEC-06 reply clause, the live part
of T-SEC-18, and the reading of the deployed parts of T-SEC-05, T-SEC-07
and T-SEC-08). The answer said that merging the pull request needs a
further approval.

## Request 2

The owner approved the operations listed in that answer, said that every
decision is taken as the agent recommends, asked to drop repeated checks
and verification, and asked to move M4 to delivery and acceptance as fast
as possible.

## Reading

- Approved: merging origin/main into `a3/m4-security`, pushing that branch,
  opening a pull request, and marking M4 complete once the clauses are
  settled as recorded in ADR 0048.
- Not approved by this message: merging the pull request into main. The
  answer the owner approved says that step needs a further approval.
- "Drop repeated checks": each check is run once on the final head; no
  further review rounds.
