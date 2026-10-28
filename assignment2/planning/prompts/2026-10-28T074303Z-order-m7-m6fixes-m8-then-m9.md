# Owner Instruction: M7 and the M6 Fixes, Then the M8 Deployment; Hold M9a Until M8 Is Complete

- Captured at (UTC): 2026-10-28T07:43:03.090Z, from the owner's message in the coordinating
  session.
- Source: the project owner, writing directly in the coordinating session.
- Capture mode: the owner wrote in Chinese. This is the coordinator's English
  translation.
- Relevant milestones: M7, the M6 fixes, M8, M9.
- Amends: `four-pr-preapproval-record-20261028T071000Z.md`. The pre-approval still
  covers M7 and the M6 fixes. It no longer covers merging M9a now.

## Instruction (translation)

"After M7 and the M6 fixes are done, go ahead with the M8 deployment. Do not merge
M9a yet. M9 waits until M8 is complete and the report is completed, and is pushed
only then."

## Effect

- Order: M7 (PR, under the 07:10:00Z pre-approval), then the M6 fixes (PR, under
  the same pre-approval), then the M8 deployment and live verification (under the
  05:45:32Z approvals), then M9.
- M9a (`a2/m9-evaluation`) is not pushed or merged now. After M8 is complete, M9's
  report is completed: the live latency, TTFT, cold-start and cost sections
  (M9b), measured on the deployed build. Only then is M9 pushed. That push, PR and
  merge go to the owner for approval at that time.
- The open question of whether the RAGAS run on the M6 freeze build is disclosed as
  is or rerun on the final code is asked when M9 is completed.

## Why this record is outside the repository

The coordinator does not commit. The M8 work unit commits this record unchanged,
because it sets M8's start, and M9 commits an identical copy at the same path.
