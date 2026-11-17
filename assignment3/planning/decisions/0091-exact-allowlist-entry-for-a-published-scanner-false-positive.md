# ADR 0091: One Exact Allowlist Entry for a Published Scanner False Positive

- Captured at (UTC): 2026-11-16T22:52:25Z (clock).
- Status: accepted as an agent proposal adopted under the owner's general
  pre-approval of all operations and adoption of the agent's recommendations
  (`planning/prompts/2026-11-15T085814Z-owner-window-first-and-no-rerun.md`;
  `planning/prompts/2026-11-15T181721Z-owner-keep-window-and-finish-remaining-work.md`).
  The owner did not confirm this change explicitly.
- Relevant milestone: M9 (security workflow of `../AGENTS.md`).
- Source: `planning/evidence/m9-scanner-review-20261116.json`; CI runs
  43853536297 and 43853577811 on 9414f4e (every test passed; the history
  scan step failed).
- Decision ID: ADR-0091.

## Context

Commit dca1142 of the M9 tool tests, already pushed, held a synthetic fixture
value for the ledger field `event_key_sha12` that the default rule
generic-api-key reports. Commit 9414f4e removed it from the tree, but the CI
step "Scan the Assignment 3 history" scans every ref, so it fails on every
run while that commit is in a ref, and after a merge it would fail on main
for good. Published history is never rewritten (`../AGENTS.md`). The scanner
configuration already allowed an allowlist entry "only for an exact,
reviewed public value (field, value, and path together), with a
scanner-review report"; the test `tests/test_secret_scan.py` was stricter
and allowed none.

## Decision

1. `.gitleaks.toml` gets one `[[allowlists]]` entry with `condition = "AND"`:
   the path `^assignment3/tests/test_m9_window_script\.py$` and the whole
   line (`regexTarget = "line"`) must both match; the line pattern is
   anchored at both ends and holds the field name and the fixture value
   exactly as committed in dca1142 (the configuration shows it). No
   directory, rule, commit or stopword is allowlisted.
2. `tests/test_secret_scan.py` accepts only entries of that exact shape: one
   anchored path, one anchored whole-line pattern, condition AND, no
   commits, stopwords or target rules, and a description that names a
   scanner-review report which exists under `planning/evidence/`.
3. The review, the fingerprint and the checks after the entry are in
   `planning/evidence/m9-scanner-review-20261116.json`.

## Alternatives

- Close PR 60, re-author the M9 work without dca1142 and delete the remote
  branch: rejected; it discards published commits and their review trail,
  which is close to rewriting history.
- A `.gitleaksignore` with the fingerprint: rejected; the CI scan runs at the
  repository root, so the file would be a root-level change, and the
  fingerprint carries a line number that later tools may compute
  differently.
- Allowlisting the commit: rejected; it would hide any other finding in it.

## Consequences

- Grading risk: none; the secret scan still covers every file and commit,
  and the review shows the value is synthetic.
- Technical risk: a real secret with exactly this field, value and path is
  impossible in practice; any other value on that line is still reported.
- Cost: none.
