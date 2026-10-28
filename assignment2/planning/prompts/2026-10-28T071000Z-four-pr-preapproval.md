# Owner Pre-Approval: Push, PR and Merge of the Page Follow-Up, M7, the M6 Fixes, and M9a

- Captured at (UTC): 2026-10-28T07:10:00.886Z, the time of the owner's answer in the
  coordinating session.
- Source: the project owner, answering directly in the coordinating session.
- Capture mode: the owner selected an option written in Chinese. This record is a
  reviewed English rendering of the question and the selected option.
- Relevant branches:
  - `a2/m6-ui-fixes` (the page follow-up, head 4ac5173 when asked);
  - `a2/m7-container` (head c7c1c8c);
  - `a2/m6-fixes` (in progress);
  - `a2/m9-evaluation` (head 53f3079).

## Question

The question asked whether to pre-approve the push, PR and merge of these PRs, in
this order: the page follow-up, then M7, then the M6 fixes, then M9a.

Before each PR is merged:
- the latest main is merged into its branch;
- the full export check runs on the exact head: all tests, plus Gitleaks;
- the coordinator reviews it at hybrid depth.

A PR merges only if all of this passes with no blocking or major issue. Each merge:
- pushes only that PR's branch;
- uses a merge commit;
- is locked to the verified head.

If anything fails, the coordinator stops and asks the owner.

## Selected option

"Pre-approve all four". The option text said:
- The coordinator merges them one at a time, in order, and reports after each
  merge.
- Stated risk: M9a's RAGAS results were run on the M6 freeze build. The later page
  fixes and M6 fixes change application code. M10's release check (T-PKG-04) will
  therefore find that the code evaluated differs from the final version.
- At M10 the evaluation will then be either disclosed as it stands, or rerun on the
  final code (about USD 20). The coordinator asks the owner which at M10.

Option not selected: "Ask me before each PR is merged".

## Why this record is outside the repository

The coordinator does not commit, and committing this record on any of these
branches would change a verified head. The next work unit after these merges
commits it unchanged, together with the merge outcomes.
