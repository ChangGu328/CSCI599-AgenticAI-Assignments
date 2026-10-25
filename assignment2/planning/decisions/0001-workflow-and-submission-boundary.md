# ADR 0001: Assignment 1 Workflow and the Assignment 2 Boundary

- Captured at (UTC): 2026-10-25T08:16:24.117940+00:00
- Status: accepted by explicit owner instruction.
- Relevant milestone: M0; applies to every milestone.
- Source: [owner request](../prompts/2026-10-25T081624Z-start-a2-planning.md).
- Branch: `a2/m0-planning`, from `56a5e3661437f71b1118c6ccfc9d25644b3fa3b5`.

## Context

The owner asked for a workflow similar to Assignment 1 that ensures code quality
and traceability, with a check item for every scoring point. The owner also asked
that Assignment 2 code live in `assignment2/`, stay self-contained, and that
commits include only the required Assignment 2 content.

## Decision

1. Reuse the Assignment 1 process: a fresh branch per milestone, PR-only updates
   to main, automatic prompt and decision capture with English translations,
   numbered ADRs, an append-only event ledger, immutable evidence snapshots,
   commands recorded through the workflow utility, and held-out acceptance after
   a code freeze.
2. Copy the needed tooling (`scripts/workflow.py`, ignore rules, and later the
   secret-scan configuration and foundation tests) into `assignment2/`. Nothing
   imports from `assignment1/` or the repository root.
3. Make the rubric the plan's backbone: every clause and trap maps to a
   requirement, a check, and a milestone, and `tests/test_traceability.py`
   enforces that mapping.
4. Commits on Assignment 2 branches touch only paths under `assignment2/`. Root
   files (root README, root AGENTS.md, GitHub workflows) change only after a
   separate owner approval, in their own small branch and PR.
5. The instructor's handout and docs folder stay read-only and outside the
   repository. Their digests identify the version the plan follows.

## Alternatives

- Share one workflow utility at the repository root: rejected, because it breaks
  the standalone-assignment rule.
- Copy the instructor docs into `assignment2/docs/`: rejected by default. The
  graded `docs/` must hold the student's own architecture and evaluation
  documents, and the instructor material is reference input.

## Consequences

- Without a root-level CI workflow, exact-head CI is unavailable for Assignment 2
  PRs. Proposed decision D7 in ADR 0002 asks the owner to approve one.
- The copied workflow utility starts with a reduced required-file list. Each
  milestone extends the list when its files exist.
