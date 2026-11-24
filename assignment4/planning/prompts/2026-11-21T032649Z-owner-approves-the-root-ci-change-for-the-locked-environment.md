# The Owner Approves the Root Workflow Change for the Locked Environment

- Captured at (UTC): 2026-11-21T03:26:49Z
- Source: project owner, current conversation; a button reply in the desktop
  application.
- Capture mode: verbatim. The reply is the English label of a button. The agent
  wrote both the question and the label; the owner chose it.
- Capture note: the reply arrived shortly before this clock reading; its exact
  arrival time was not captured.
- Milestone: M1 and M2 (ADR 0031 item 3; ADR 0032; check T-GATE-05).
- Authority: explicit user instruction, in answer to the agent's question.
- Working branch: this record is kept on `a4/m1-risk-spikes` at `4e2a318`; the
  root change goes on a branch of its own from `origin/main` at `a2bec1f`.

## Translated request

The agent's question, shown in the next-step box: "Approve the root CI change:
own branch, push, PR, merge after CI?" The buttons were "Approve, PR and merge"
and "Approve, PR only". The owner's reply:

"Approve, PR and merge"

The change, as the agent's closing message described it (written in Chinese,
translated): the workflow `.github/workflows/assignment4-offline.yml` first
checks that the lock file matches the project file and installs the locked
environment (the groups dev and world); ruff, the format check, mypy and the
unit tests then run in that environment, so the cooling window also governs
the workflow's tools. A PostgreSQL service container pinned by digest serves
the database tests, with `A4_TEST_DATABASE_URL`, `A4_REQUIRE_DATABASE=1` and
`A4_REQUIRE_WORLD_PACKAGES=1`. The clean export runs its checks in a locked
environment kept outside the export. A change to the workflow file itself
starts a run.

## Agent interpretation

Explicit in the owner's reply:

- The root change is approved: on a branch of its own, pushed, with a pull
  request, and merged once the workflow passes.

Agent reading, not the owner's words:

- The approval covers one root change: the workflow file
  `.github/workflows/assignment4-offline.yml` as described, on a new branch
  from `origin/main` that touches nothing else; its push by its explicit name;
  one pull request; and its merge with a merge commit locked to the exact head.
- The repository's conditions still apply: the push gate passes immediately
  before the push; the workflow passes on the exact head; an independent review
  of the change finds nothing that blocks the merge. A failure or a new commit
  stops the merge until the conditions hold again; a fix inside this file needs
  no new approval.
- The text of `AGENTS.md` that says the workflow runs ruff and mypy through
  uvx is updated afterwards in an Assignment 4 pull request, because this
  branch touches only the root file.

Not granted by the reply: any other root change, or a push of another branch.
