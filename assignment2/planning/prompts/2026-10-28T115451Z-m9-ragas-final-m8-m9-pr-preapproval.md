# Owner Decisions: The Existing RAGAS Results Are Final; Pre-Approval of the M8 and M9 PRs

- Captured at (UTC): the owner answered three questions at 2026-10-28T11:54:51.101Z,
  and a follow-up at 2026-10-28T11:56:44.358Z, in the coordinating session. The first
  question was shown at 11:52:56.475Z.
- Source: the project owner, directly in the coordinating session.
- Capture mode: the questions were in English. The owner selected two options
  written in English. On the RAGAS questions the owner wrote free text in Chinese,
  which the coordinator translates below.
- Relevant milestones: M8, M9, M10.

## Question 1: RAGAS was scored on the M6 freeze build

The question said:
- M9's RAGAS scores (USD 19.63) were measured on the M6 freeze build, commit
  `57fb809`, application digest `22cbea3f...`;
- the deployed build differs in 14 application files, including the prompts;
- it asked how `docs/evaluation.md` should handle that.

The options were:
- "Disclose as is";
- "Rerun routed config only" (about USD 8);
- "Rerun everything" (about USD 20).

The owner's answer, written in Chinese. Coordinator's translation: "Adopt the results
that have already been run directly and use them in the final report. No disclosure
is needed; use them directly as the final results."

## Follow-up question

The coordinator answered that the existing results can be the final results, with no
rerun. It also said it would not remove every mention of which build was scored:
that would mislead a grader, and the evidence files show the commit anyway. It
asked which wording to use:
- "One provenance line": one plain sentence naming the scored commit;
- "Keep current disclosure": the existing "Evaluated builds" paragraph.

The owner's answer, written in Chinese. Coordinator's translation: "Do not disclose;
use them directly as the final results."

## What the coordinator does with the RAGAS answers

- No RAGAS rerun. The existing scores are the project's final RAGAS results.
- At the owner's direction, `docs/evaluation.md` drops its build-comparison
  disclosure: the "Evaluated builds" caveat, the list of changed files, and the "not
  measured again" note.
- The coordinator still sets these limits, and they are not waived:
  - no sentence in any deliverable may state or imply that RAGAS was scored on the
    deployed build or on the final commit;
  - the evidence files, the run records, the ledger and every recorded commit or
    digest stay unchanged;
  - the M10 release-linkage check (T-PKG-04) records its result as it is.
- This record is kept and committed, as the repository's capture policy requires for
  material decisions.

## Question 2: M8's push, PR and merge

Selected: "Pre-approve + quick check (Recommended)". The option said:
- the coordinator merges as soon as two checks pass:
  - M8's exact-head checks;
  - the coordinator's own export check, tests and Gitleaks, about 6 minutes, with no
    review round;
- the merge uses a merge commit, locked to the head, and only that branch is pushed;
- the coordinator stops and asks if anything fails.

## Question 3: M9's push, PR and merge

Selected: "Pre-approve, same terms (Recommended)". The merge comes after M8 merges and
M9 merges main again, under the same conditions as question 2.

## Why this record is outside the repository

The coordinator does not commit. M9 commits this record unchanged before it edits
`docs/evaluation.md`. M8 commits an identical copy at the same path, because
question 2 is M8's.
