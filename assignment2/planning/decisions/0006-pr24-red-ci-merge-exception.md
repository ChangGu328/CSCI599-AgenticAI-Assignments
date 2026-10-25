# ADR 0006: PR #24 Merged With an Unrelated Failing Check

- Captured at (UTC): 2026-10-25T10:24:53.366120+00:00
- Status: accepted by explicit owner instruction (an exception, not a policy).
- Relevant milestone: M0 follow-up, recorded in M1.
- Source: [owner instructions](../prompts/2026-10-25T102453Z-pr24-merge-exception.md).
- Evidence: `../evidence/m0-merge-outcomes-20261025.json`.

## Context

PR #24 changed only the root `README.md` and `AGENTS.md`. Because it changed
root `AGENTS.md`, it triggered the Assignment 1 workflow. ADR 0005 requires that
workflow to pass on the exact head before a merge.

Both runs on head `39779b4` failed at one step, "Audit locked dependency
environment". All other executed steps passed, and steps 18-19 were skipped
after the failure. `pip-audit` reported 7 advisories in 4 packages locked by
Assignment 1, published after that workflow last passed on 2026-10-11:

- certifi;
- fastmcp;
- filelock;
- opentelemetry-api.

A local `pip-audit` run in the Assignment 1 environment reproduced the same 7
advisories. The diff could not have caused them.

## Decision

The owner chose to merge PR #24 as a recorded exception. The agent first
re-verified that the head, the two-file diff, and the single failing step were
unchanged. It merged with `--match-head-commit` and stated the exception in the
merge commit message (merge commit `3adaa7e`).

## Alternatives

- Upgrade the four Assignment 1 dependencies first, then rerun PR #24. Not
  chosen. An Assignment 1 runtime dependency change requires that assignment's
  full ADR 0013 acceptance cycle. That work is proposed as a separate task.

## Consequences

- The Assignment 1 workflow fails on `main` until its locked dependencies are
  upgraded. Any PR that touches `assignment1/**`, root `AGENTS.md`, root
  `.gitignore`, or that workflow will show the same failure.
- This exception covers PR #24 only. Later merges still need their own passing
  checks, or a new explicit owner exception.
- Assignment 2 is unaffected: it has its own dependency lock, and its merges
  follow ADR 0005.
