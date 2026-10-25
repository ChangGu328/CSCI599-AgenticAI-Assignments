# ADR 0005: No Root CI; Merge After Local Exact-Head Checks

- Captured at (UTC): 2026-10-25T10:10:32.072814+00:00
- Status: accepted by explicit owner instruction.
- Relevant milestone: M0 (D7); applies to every Assignment 2 PR.
- Source: [owner instruction](../prompts/2026-10-25T101032Z-m0-close-and-merge-without-ci.md).

## Context

The merge rule required successful CI on the exact PR head. Assignment 2 has no
GitHub workflow, and the owner decided that the root does not need one (D7).
The owner authorized merging once M0 meets its exit gate.

## Decision

1. No root GitHub workflow is added for Assignment 2.
2. An Assignment 2 PR may merge without CI, after the PR diff is reviewed and the
   following checks pass on the exact PR head commit:
   - all assignment-local tests (`python3 -m unittest discover -s tests`, plus the
     later pytest, ruff, and mypy suites once they exist);
   - `workflow.py check`;
   - the same checks in a standalone copy exported from that commit with
     `git archive`;
   - Gitleaks 8.30.1 on staged content, on the Assignment 2 history (with this
     assignment's configuration), and on the full history (with the Assignment 1
     configuration, because the Assignment 1 workflow scans all history).
3. Recording those results in the repository would create a new head. So the
   exact-head results are posted as a PR comment before the merge, and the next
   work unit's first evidence record links the comment and the merge outcome.
4. A PR that touches root files covered by the Assignment 1 workflow
   (`AGENTS.md`, `.gitignore`) still waits for that workflow to pass on its exact
   head.

## Alternatives

- Add a root Assignment 2 workflow: declined by the owner.
- Record the exact-head results in a follow-up commit before merging: rejected,
  because each recording commit would change the head again.

## Consequences

- There is no independent hosted environment check. The standalone-copy run and
  the local scans replace it, and their limits are stated in each PR comment.
- Root `AGENTS.md` states this exception, so the root and assignment rules agree.
