# Synchronize Documentation, Then Push, Review, and Merge

- Capture time (UTC): 2026-10-01T06:18:06Z.
- Source: owner chat instruction in an interactive Claude Code session.
- Acting agent: Claude Code with Claude Opus 5.5 (`claude-opus-5-5`).
- Capture mode: faithful English translation of a mixed Chinese and English message;
  the English phrases "push the branch and open PR" are the owner's own words.
- Branch: `fix/a1-heldout-unbounded-budgets` at
  `8e7a94d0caf8e8293bc42b254a4f79c8bcf26c2e`, which contains the unmerged
  `fix/a1-output-budget` commits.
- Requirements: DOC-01, DOC-02, OWNER-05, OWNER-07, OWNER-08, OWNER-09.

## Owner instruction (English translation)

First make sure that the decision updates above have been reflected in the related
documentation, including AGENTS.md and the README. Then push the branch and open a
PR. Automatically review it, merge the PR for me, and close it.

## Effect and agent interpretation

- Audit the documentation for statements that no longer match ADR 0018, ADR 0019,
  and ADR 0020, and correct them on the same working branch. Continuing the same
  repair task reuses its branch.
- Push only the explicitly named working branch. Its single PR targets `main` and
  carries both stacked branches' commits, because the lower branch alone has an open
  held-out gate. Never push to `main` directly.
- "Automatically review" is read as a full-diff review by the agent, plus passing
  local checks and successful CI for the exact final PR head. Merge only through
  GitHub after those pass; merging closes the PR. Then fetch and fast-forward local
  `main` from `origin/main`.
- The owner authorizes this specific push, PR, and merge only. Container, GCP, and
  `.env` changes remain out of scope.
