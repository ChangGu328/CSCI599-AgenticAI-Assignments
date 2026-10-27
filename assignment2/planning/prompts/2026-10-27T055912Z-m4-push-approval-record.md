# Owner Approval: Push the M4 Branch, Open the PR, Post the Exact-Head Checks

- Captured at (UTC): 2026-10-27T05:59:12.620926+00:00
- Source: project owner, directly in the M4 session (the session's next-step box),
  2026-10-27.
- Capture mode: the owner's English words, quoted.
- Relevant milestone: M4 (PR for `a2/m4-supervisor-agents`).
- Authority: explicit owner approval for one push, one PR, and one PR comment; no
  merge.
- Working branch: `a2/m4-supervisor-agents`, head `35ad7fa`.

## Instruction (quoted)

"Owner approval: push a2/m4-supervisor-agents (that branch only), open the PR, and
post the exact-head check results for 35ad7fa as a PR comment. Do not merge."

## Effect

- Push only `refs/heads/a2/m4-supervisor-agents`; never a ref named main.
- Open a PR against `main` and post the exact-head checks for `35ad7fa` as a PR
  comment (ADR 0005).
- Do not merge; a merge needs a separate approval.

## Why this record is committed in the next work unit

Committing it on the M4 branch would create a new head, and the exact-head
checks the owner asked to post would then describe a different commit (ADR 0005,
item 3; the same as the PR #24 instructions recorded in the M1 work unit). The
record is saved here unchanged, outside the repository, and the next work unit
commits it first, with the PR URL and the merge outcome.
