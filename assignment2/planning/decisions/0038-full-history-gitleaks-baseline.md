# ADR 0038: The Full-History Gitleaks Check Uses a Reviewed Baseline; Assignment 1 Is Left Alone

- Captured at (UTC): 2026-10-27T18:00:10.398525+00:00
- Status: accepted by an explicit owner decision, relayed by the coordinating
  session. The baseline mechanics are this session's design.
- Relevant milestone: M5 (exact-head checks); open item for M10 (T-AUDIT-01).
  Requirement SEC-01; check T-SEC-01.
- Source: [owner decision](../prompts/2026-10-27T175853Z-leave-a1-alone-baseline-full-history-scan.md).
- Supersedes, in part: [ADR 0005](0005-no-root-ci-local-exact-head-checks.md) item 2
  (the form of the full-history Gitleaks check) and
  [ADR 0037](0037-recorder-digest-format-and-gitleaks-review.md) decision 4 (no
  change to `assignment1/.gitleaks.toml` now).
- Evidence: `../evidence/m5-gitleaks-baseline-proof-20261027.json`,
  `../evidence/m5-scanner-review-20261027.json`.

## Context

ADR 0037 removed the cause (the recorder format) and allowlisted the 246 reviewed
public test-file digests in the Assignment 2 configuration. The full-history check
of ADR 0005 runs with the Assignment 1 configuration, because the Assignment 1
workflow scans the whole history with it, and that configuration still reports the
246 findings.

## Decision 1: leave Assignment 1 alone for now (owner)

No root or `assignment1/` change. The risk, as the owner was told it: the
Assignment 1 workflow (`gitleaks git . --config assignment1/.gitleaks.toml
--log-opts=--all`) will report these 246 findings ("leaks found") the next time it
runs, which happens only on an Assignment 1 or root change; if Assignment 1 is looked
at during a regrade, that looks like a leaked key. The fix is deferred to the next
Assignment 1 change cycle: the same eleven exact field and digest pairs, limited to
`assignment2/planning/events/`, in the Assignment 1 configuration. M10's final audit
(T-AUDIT-01) carries this as an open item.

## Decision 2: the full-history check adds a committed baseline (owner, design)

The ADR 0005 full-history check becomes:

```sh
gitleaks git . --config assignment1/.gitleaks.toml --redact=100 --log-opts=--all \
  --baseline-path assignment2/security/gitleaks-a1-config-baseline-20261027.json
```

- The baseline holds exactly the 246 reviewed findings (the same commit, file, and
  line set as the scanner review), generated with `--redact=100`, so it holds no
  matched value. It repeats commit metadata (author, email, date, message) that is
  already in the repository history.
- Gitleaks matches a baseline entry by rule, file, lines, columns, commit, author,
  date, message, and entropy, and compares the matched text only when the scan is
  not redacted. So the check must run with `--redact` (the Assignment 1 workflow
  uses `--redact=100`); without it, all 246 are reported again.
- Entries name commits, so they stay valid only while those commits stay in the
  history: Assignment 2 PRs are merged with a merge commit, never squashed or
  rebased.
- Proofs (evidence file): with the baseline, the full history is clean; a new
  digest finding planted in an event in a scratch clone is still reported; the
  baseline file itself triggers no rule under either configuration.

## Alternatives considered (owner)

- **Change the Assignment 1 configuration** (recommended to the owner): the same
  eleven exact pairs on a root branch, merged as a recorded exception. Not chosen
  now.
- **A root `.gitleaksignore`** with 246 commit-bound fingerprints. Not chosen.
- A second question (who would carry out and merge a root change) was answered "the
  coordinator" and is moot, because no root change was chosen.

## Consequences

- `assignment2/AGENTS.md` states the baseline form of the check and the merge-commit
  rule.
- Any new finding outside the baseline fails the check as before; the baseline grows
  only by a new reviewed decision.
