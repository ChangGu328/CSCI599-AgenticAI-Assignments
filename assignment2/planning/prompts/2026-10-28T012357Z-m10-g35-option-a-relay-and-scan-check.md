# Coordinator Relay: G35 Option A, and the Instruction to Add a T-PKG Scan Check

- Captured at (UTC): 2026-10-28T01:23:57.282823+00:00, when this session processed the
  message.
- Source: the coordinating Claude Code session (`local_bacf90de-a09c-4012-8289-2aca1802898c`),
  as a cross-session message to this M10 preparation session.
- Capture mode: the coordinator wrote in English. The owner's choice itself is in
  [the owner decision record](2026-10-28T011814Z-m9a-budget-and-g35-approval.md)
  (question 2, captured at 2026-10-28T01:18:14.961Z), committed here unchanged
  (sha256 `245e50c79d7733e6ce2d6309e33543b5cdf0d0d3ea5a779451b843846a3656c4`). The
  implementation details and the added check below are the coordinator's words; the
  message does not say the owner chose them.
- Relevant milestone: M10. Requirement SUB-02; checks T-PKG-02 and a new T-PKG check.
  Audit item G35.

## The message (the coordinator's words, lightly reformatted)

"On question 2 (G35) the owner selected 'A: keep the events, add a README note'. So:
- The ZIP keeps `planning/events`.
- The README gets a 'Secret scanning' section. It names the 246 reviewed digests,
  cites `planning/evidence/m5-scanner-review-20261027.json` and ADR 0037/0038, and
  gives the command that scans the extracted tree with the shipped `.gitleaks.toml`.
- The release manifest records both results: 0 with the assignment config, and 246
  with default rules, all generic-api-key in planning/events.
Add a T-PKG check that the README section exists and that the recorded counts match a
fresh scan of the built ZIP."

## Effect

- [ADR 0072](../decisions/0072-g35-keep-events-scan-disclosure-t-pkg-05.md) records
  the decision and the new check T-PKG-05.
- `scripts/package_source.py build` records both Gitleaks results in the release
  manifest; `verify` with the release manifest rescans the extracted ZIP, compares the
  counts with the recorded ones, and checks the README section.
- No `--omit` of `planning/events` is used for the submission ZIP.
