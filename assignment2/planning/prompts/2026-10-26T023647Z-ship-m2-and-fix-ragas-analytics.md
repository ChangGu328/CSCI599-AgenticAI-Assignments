# Owner Decisions: Fix RAGAS Analytics in M2, Then Ship M2

- Captured at (UTC): 2026-10-26T02:36:47.962574+00:00
- Source: project owner, through two structured questions in the coordinating
  Claude Code session, relayed to this M2 session. This session did not see the
  original exchange.
- Capture mode: faithful English translations of the selected options, which
  were written in Chinese and are not copied into the repository.
- Relevant milestone: M2 delivery. Requirements SEC-01 and SUB-12.
- Authority: explicit owner decisions.
- Working branch: `a2/m2-rag-pipeline`, head `fd30b86`.

## Decision 1: delivery (translated)

Option label: "Push and merge (recommended)".

Option text: "Per ADR 0005: run full checks on an exported clean copy, push only
a2/m2-rag-pipeline, open a PR with the check results, merge with the head
pinned, then fast-forward your local main."

## Decision 2: RAGAS analytics (translated)

Option label: "Fix it in M2 before merging (recommended)".

Option text: "Allow M2 to turn analytics off in scripts/compatibility.py before
RAGAS is imported, by setting RAGAS's opt-out switch, and add a test
preventing regression. A small change; then rerun all checks before merging.
This avoids sending unnecessary data to a third party."

## Execution conditions (relayed by the coordinating session)

- Record both decisions.
- M2's ownership now includes `scripts/compatibility.py`, only for this
  opt-out and its test.
- Use the opt-out exactly as the installed ragas 0.4.3 source defines it:
  - set it before any RAGAS import;
  - never override an explicit user setting;
  - add a test that fails if it is removed;
  - apply the same to `src/eval/ragas_eval.py`.
- Then rerun every check on the final head. The exact-head checks run on a
  `git archive` export:
  - foundation unittest, pytest, ruff and format, mypy;
  - `workflow.py check`, the dependency audit, and the offline probes;
  - the Firestore saver on the emulator;
  - the M2 index check, where it applies;
  - Gitleaks on staged content, on the Assignment 2 history, and on the full
    history with the Assignment 1 configuration.
- Push only `a2/m2-rag-pipeline`. Open the PR and post the results as a
  comment. Merge with `gh pr merge --merge --match-head-commit <head>`.
- Fast-forward the main checkout, keeping `assignment2/.env` intact.
- If any check fails or the change grows beyond this, stop and ask. The cost
  ceiling is unchanged. On a usage or spend limit, stop at a recorded point.

## Effect

ADR 0016 records the opt-out change and the ownership extension.
