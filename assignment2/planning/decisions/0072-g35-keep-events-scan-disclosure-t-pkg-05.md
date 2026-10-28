# ADR 0072: The Source ZIP Keeps the Ledger Events and Discloses the Reviewed Default-Rule Findings (G35, T-PKG-05)

- Captured at (UTC): 2026-10-28T01:23:57.282823+00:00
- Corrected by [ADR 0073](0073-application-file-set-and-adr-corrections.md): the names of
  the verify report fields in Decision 3.
- Status: accepted. Decision 1 is the owner's (option A, 2026-10-28T01:18:14Z).
  Decision 2 (the check) is the coordinator's instruction. The tool behaviour in
  decision 3 is this session's design within both.
- Relevant milestone: M10. Requirement SUB-02; checks T-PKG-02 and the new T-PKG-05.
  Audit item G35.
- Sources: [owner decision record](../prompts/2026-10-28T011814Z-m9a-budget-and-g35-approval.md)
  (question 2) and [coordinator relay](../prompts/2026-10-28T012357Z-m10-g35-option-a-relay-and-scan-check.md).
- Related: [ADR 0037](0037-recorder-digest-format-and-gitleaks-review.md) (the review
  and the exact allowlist), [ADR 0038](0038-full-history-gitleaks-baseline.md) (the
  history baseline), [ADR 0071](0071-release-linkage-t-pkg-04-and-plan-edits.md).
- Snapshots: `../evidence/*-before-adr-0072-20261028.md` and
  `../evidence/*-after-adr-0072-20261028.md` for `TEST_PLAN.md`, `REQUIREMENTS.md`, and
  `MILESTONES.md`.

## Context

With Gitleaks 8.30.1, a scan of the extracted source ZIP with the shipped
`.gitleaks.toml` finds nothing. A scan with the default rules only (or of the folder
above the extracted `assignment2/`, where Gitleaks does not load that file) reports 246
`generic-api-key` findings, all in `planning/events/`. They are SHA-256 digests of public
test files, written next to the file names by the recorder in 46 event files before
ADR 0037 changed its format. Event files are immutable records. The owner was offered
three options (keep the events with a README note; leave the events out; a flat ZIP)
and the stated risk of A: a TA may see the 246 before reading the note.

## Decision 1: keep the events and disclose (owner, option A)

- The submission ZIP keeps `planning/events/`; `--omit planning/events` is not used.
- The README gains a "Secret scanning" section: the scan command with the shipped
  configuration and its result, the default-rule count and where the findings are, why
  they are not secrets, and the review report
  (`planning/evidence/m5-scanner-review-20261027.json`), ADR 0037, and ADR 0038.
- The release manifest records both scan results.

## Decision 2: a check (coordinator)

T-PKG-05 (secret-scan disclosure, offline, M10), under SUB-02, passes only when:

- the README in the ZIP has that section and names the reviewed count, the review
  report, ADR 0037, ADR 0038, and the command;
- a fresh scan of the extracted ZIP with the shipped configuration finds nothing;
- a fresh default-rule scan matches the release manifest's recorded count, rules, and
  folders, and its count equals the README's.

## Decision 3: tool behaviour

- `package_source.py build` extracts the ZIP it wrote into a temporary directory, scans
  it with the shipped configuration and with the default rules only, and records
  `secret_scan` in the release manifest: the Gitleaks version, and per scan the finding
  count, rule IDs, and top-level folders. No matched value is recorded (`--redact=100`).
  `--final` requires Gitleaks to be installed.
- `verify --manifest <release manifest> --gitleaks both` rescans and reports
  `secret_scan_matches_manifest` and `readme_section` results; any mismatch is a
  problem, so the report fails.
- The ZIP itself is unchanged by the scan, so its digest stays deterministic for a
  commit.

## Alternatives considered (owner)

- **B: leave `planning/events/` out of the ZIP.** Not selected.
- **C: keep the events and drop the ZIP's top-level folder.** Not selected.

## Consequences

- A TA running stock rules on the parent folder still sees 246 findings until reading
  the README section; that is the risk the owner accepted.
- If a future change adds or removes default-rule findings, the README count, the
  recorded count, and the fresh scan disagree and T-PKG-05 fails until the new findings
  are reviewed and the README is updated.
