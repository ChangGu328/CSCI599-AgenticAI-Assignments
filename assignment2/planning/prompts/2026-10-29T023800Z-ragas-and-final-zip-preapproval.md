# Owner Pre-Approval: Merge the RAGAS Rerun Branch and the Final Packaging, Rebuild the Final Submission ZIP

- Captured at (UTC): 2026-10-29T02:38:00.490Z, the time of the owner's message in the
  coordinating session.
- Source: the project owner, writing directly in the coordinating session.
- Capture mode: the owner wrote in Chinese. This is the coordinator's English
  translation.
- Relevant milestones: M9 (the RAGAS rerun on the final build) and M10 (the final
  packaging).
- Confirms: `docs-merge-and-ragas-rerun-record-20261029T012749Z.md`. That record read
  "do a second ZIP" as approving these merges. This message states it outright.

## State when the message arrived

- Main was `0a9bfb0`, after PR #39 (the docs fix round).
- The RAGAS rerun had passed:
  - it ran 01:33:37Z to 02:09:57Z, from a clean `52afd05`;
  - application digest `2613d8dc`, equal to the deployed build commit `8016915`;
  - USD 20.57 of the USD 30 cap, 200 judge passes, no NaN;
  - routed scores: faithfulness 0.908, answer relevance 0.826, context precision
    0.789, context recall 0.911.
- Branch `a2/m9-ragas-final` was at `c4c1fee`, with its exact-head checks running.

## Instruction (translation)

"I pre-approve merging the branches with the changes above, and repackaging the final
submission version, to prepare the assignment submission."

## Effect

- The coordinator merges `a2/m9-ragas-final` once two things pass:
  - M9's exact-head checks;
  - the coordinator's quick export check (tests and Gitleaks).
- M10 then builds the final ZIP and its release manifest on a new branch from that
  main.
- The coordinator merges that branch on the same terms. It rebuilds the ZIP from main,
  compares the bytes, and sends it to the owner for upload.
- Each merge uses a merge commit locked to its head, and only that branch is pushed.
- If anything fails, the coordinator stops and asks the owner.

## Why this record is outside the repository

The coordinator does not commit. M10 commits this record unchanged on the final
packaging branch.
