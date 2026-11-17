# ADR 0072: Owner Pre-Approves the M7 Operations and Asks for the Most Necessary Checks Only

- Captured at (UTC): 2026-11-15T07:06:00Z
- Status: accepted; owner decision (the instruction is the owner's; the list
  of operations and checks below is the agent's reading of it).
- Relevant milestone: M7.
- Source: `planning/prompts/2026-11-15T062624Z-owner-pre-approves-all-m7-operations.md`.
  The owner repeated the same instruction while the agent was working ("keep
  only the necessary checks, leave out repeated reviews and checks, push the
  M7 acceptance forward as soon as possible"); the repeat adds nothing new
  and has no separate record.
- Decision ID: ADR-0072.

## Decision

1. Pre-approved for M7: commits on `a3/m7-deploy`; pushing that branch only;
   a pull request; marking M7 complete after CI passes on the pull-request
   head; merging with a merge commit after CI passes on the exact final head.
   The Assignment 3 cloud resources of ADR 0070 points 9 and 10 and the
   bounded live calls of the M7 checks are pre-approved; the cost report of
   the cost rule is still given before the first cloud action.
2. Every M7 recommendation of the agent is adopted as a decision and recorded
   as an agent proposal adopted under this approval (ADRs 0070 and 0071, and
   later M7 records).
3. Checks: each necessary check runs once on the final tree and its result is
   stored unchanged; no second review round and no rerun of a passed check.
   A clause that cannot pass in M7 is reported plainly and carried forward
   or re-decided in a record, as ADRs 0035 and 0054 did.
4. Not covered: billing, quotas, plans and budget alerts; other assignments'
   resources; any change of main except the pull-request merge; the
   owner-only actions of `AGENTS.md` (secret values for accounts, every
   sign-in, the video, the Process Log prose, the upload).

## Consequences

- Grading risk: fewer review rounds means a defect found by a reviewer in an
  earlier milestone could now reach the deployment unseen; the deployed M8
  checks and the held-out suite are the remaining net. This departs from the
  ADR 0015 preference for heavier process; the owner chose it knowingly, as
  for M4 to M6.
- Technical risk: a single run of each check can miss intermittent faults
  (the flaky M5 test is one known case); a failure is recorded and handled
  when it appears.
