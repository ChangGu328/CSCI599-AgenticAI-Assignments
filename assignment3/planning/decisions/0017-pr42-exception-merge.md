# ADR 0017: Pull Request 42 Merged as an Owner-Approved Exception

- Captured at (UTC): 2026-11-11T10:44:07Z
- Status: accepted. Owner-confirmed.
- Relevant milestone: M0.
- Source: [exception approval](../prompts/2026-11-11T104344Z-allow-pr42-exception-merge.md).
- Decision ID: D17.

## Context

Pull request 42 changed root `AGENTS.md`, root `README.md`, and added
`.github/workflows/assignment3-offline.yml`. A change to root `AGENTS.md`
triggers the Assignment 1 workflow. Both of its runs on head `200e113` (push
43005675118, pull request 43005719930) failed at step 8, the Gitleaks history
scan with the Assignment 1 configuration; steps 9 to 22 were skipped.

## Decision

The owner allowed the merge as an exception. The agent merged with a merge
commit locked to head `200e1138f383871b1a3621ac38bf6db9cd8593fb`. The merge
commit is `6905bb9ca57d2321ddeb2f631c0fc226e9c03110`, merged at
2026-11-11T10:43:47Z. The tree of main equals the tree of the verified head.

## Verification before the merge

A local run of the same scan (Gitleaks 8.30.1, Assignment 1 configuration,
redacted) reported 246 findings. With the reviewed Assignment 2 baseline of 246
known false positives it reported none, both on the pull request branch and on
all refs including `a3/m0-planning`. No finding comes from this change or from
Assignment 3.

## Alternatives

- Fix the Assignment 1 workflow first (baseline or digest-format change). Not
  chosen: it needs an Assignment 1 change cycle the owner has not requested.
- Leave root files unchanged. Not chosen: root `AGENTS.md` would contradict the
  Assignment 3 package and no CI workflow would exist.

## Consequences

- Grading risk: none identified; root files are not submission dependencies.
- Technical risk: the Assignment 1 workflow stays red on main for every change
  to root `AGENTS.md` or `.gitignore` until Assignment 1 is updated. Each such
  merge needs the owner's exception again.
- Correction: the agent had told the owner the likely failure would be the
  dependency audit. The actual failing step was the history scan.
- The Assignment 3 workflow had not run on GitHub at the time of this merge.
