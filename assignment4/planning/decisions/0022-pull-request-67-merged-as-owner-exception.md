# ADR 0022: Pull Request 67 Is Merged as an Owner-Approved Exception

- Captured at (UTC): 2026-11-20T05:04:54Z
- Status: accepted. Owner decision: merge pull request 67 although the
  Assignment 1 workflow fails on it. The merge procedure (the head lock, the
  review and the local run of the workflow's steps) is the agent's under that
  decision.
- Milestone: M0 (delivery).
- Source: [owner's reply](../prompts/2026-11-20T050452Z-owner-allows-pr67-exception-merge-and-pr68-ci-push.md); delivery record
  `planning/evidence/m0-delivery-20261120.json`; ADR 0009.

## Context

Pull request 67 carries the root change of ADR 0009: the workflow
`Assignment 4 offline verification` and the two root pointers. It changes the
root `AGENTS.md`, which triggers the Assignment 1 workflow. Both of its runs on
head `5463021` (push 44653019026, pull request 44653047515) failed at the step
"Scan repository history without exposing matched values": 936 commits
scanned, 247 findings, values redacted. The root rules let main change only
after the checks pass on the exact head, and the Assignment 1 workflow cannot
pass on any change to the root `AGENTS.md` until Assignment 1 itself changes.

## Verification before the decision

Local runs of the same scanner (gitleaks 8.30.1, the Assignment 1
configuration, values redacted):

- the root commit alone (`origin/main..5463021`): no finding;
- the ten Assignment 4 commits (`origin/main..1463d80`): no finding;
- the history of main alone: 247 findings, the number of the run;
- all refs against the reviewed baseline of Assignment 2
  (`assignment2/security/gitleaks-a1-config-baseline-20261027.json`, 246 known
  false positives): one finding beyond the baseline. It is rule
  `generic-api-key` in `assignment3/tests/test_m9_window_script.py` at commit
  `dca1142`, on main since 2026-11-16: the field `event_key_sha12` of a
  synthetic alert record in an offline test holds a 12-digit hexadecimal digest
  prefix. It is a false positive.

No finding comes from this change or from Assignment 4.

## Decision

The owner allowed the merge as an exception. The agent merges with a merge
commit locked to head `54630217cd64153183d9f880362722cd5ca70b80`, after an
independent review of the change and a local run of the workflow's steps on
the merged tree. A finding that would make the workflow fail stops the merge
and goes back to the owner. The merge commit and its time are recorded in the
evidence of the next work unit.

## Alternatives

- Change the Assignment 1 workflow first (a baseline or narrower triggers).
  Not chosen: an Assignment 1 change cycle that the owner has not asked for,
  outside the scope of Assignment 4.
- Merge pull request 68 first on local checks alone, as ADR 0009 allows until
  the workflow is on main, and pull request 67 later. Not chosen: pull request
  68 would merge without a run of the workflow on its exact head, and pull
  request 67 would still need this exception.
- Leave the root files unchanged. Not chosen: the root `AGENTS.md` would keep
  saying that the Assignment 4 requirements are unknown, and Assignment 4 would
  have no workflow (ADR 0009).

## Consequences

- Grading risk: none identified. The graders see only the submission archive,
  which holds no root file (ADR 0016).
- Technical risk: the Assignment 1 workflow stays red on main for every change
  to the root `AGENTS.md` or `.gitignore` until Assignment 1 changes, and each
  such merge needs the owner's exception again. Its history scan now reports
  one finding more than the reviewed baseline of Assignment 2.
- The Assignment 4 workflow has not run on GitHub before this merge; its first
  run is on pull request 68. A defect in the workflow file found then needs
  another root pull request and, again, this exception.
