# Owner Pre-Approval: Push, PR and Merge of M6 When Every Condition Holds

- Captured at (UTC): the owner's question at 2026-10-28T05:26:51.344Z and answer at
  2026-10-28T05:27:33.745Z, both in the coordinating session.
- Source: the project owner, directly in the coordinating session.
- Capture mode: the owner wrote in Chinese and chose an option written in Chinese.
  This record is a reviewed English rendering.
- Relevant milestone: M6 (branch `a2/m6-state-acceptance`).

## The owner's message (05:26:51Z)

Coordinator's translation: "Can M6 be merged now? Prioritize advancing M6's
delivery and merge."

The coordinator answered that M6 could not be merged yet:
- the paid runs had just started on the frozen build faf028b;
- the completion record, the exact-head checks, and the coordinator's verification
  were still open;
- the estimated merge time was about 06:50-07:00Z.

The coordinator then asked the question below.

## Question

Whether to pre-approve M6's push, PR, and merge now. The pre-approval applies only
if every condition holds; if any condition fails, the coordinator stops and asks.

Selected: "Pre-approve; merge when the conditions hold". The conditions in the
option were:
1. All three paid runs complete within their caps.
2. Held-out suite A passes its pre-registered criteria.
3. The other M6 exit checks pass.
4. M6's exact-head checks all pass.
5. The coordinator's export check and review find no blocking or major issue.

Once every condition holds, the coordinator:
- pushes only `a2/m6-state-acceptance`;
- opens the PR;
- posts the M6 and coordinator exact-head comments;
- merges with a merge commit, locked to the verified head.

If the held-out suite does not pass, or any other item fails, the coordinator
stops and asks the owner first.

Not selected: "Ask me when it is ready".

## Why this record is outside the repository

The coordinator does not commit. M6 has not produced its final head yet, so the M6
work unit commits this record unchanged before that head. The next work unit after
the merge records the PR URL and the merge outcome (ADR 0005, item 3).
