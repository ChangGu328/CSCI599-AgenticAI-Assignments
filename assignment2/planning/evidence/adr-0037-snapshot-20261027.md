# ADR 0037: Recorder Digest Format and the Gitleaks Review of M5 Recorder Events

- Captured at (UTC): 2026-10-27T17:50:21.036629+00:00
- Status: agent decisions for the coordinator's request (relayed with the owner's
  17:35:08Z decisions, `../prompts/2026-10-27T173702Z-m5-final-run-lid-closed-displays-on.md`).
  Decision 4 needs the owner's approval and is not carried out here.
- Relevant milestone: M5 (exact-head checks before the PR). Requirement SEC-01;
  check T-SEC-01.
- Evidence: `../evidence/m5-scanner-review-20261027.json`.

## Context

Gitleaks 8.30.1 reported 246 `generic-api-key` findings in the M5 branch: in a
fresh export, in the Assignment 2 history, and in the full history. All are in
recorder events (`planning/events/`, 46 files, 23 commits) written by
`workflow.py run`, which kept a `source_sha256` map of source path to SHA-256. A
key such as `tests/app/test_api_app.py` followed by a 64-hex value matches the rule
(the identifier `api_app.py` runs up to the quote). Every value is the SHA-256 of
that test file at the commit the same event records; no secret is involved.

The findings entered through the recorder-run commits, which this session made with
a helper that skipped its pre-commit routine, so no staged scan ran on them.

## Decision 1: new events never pair a path key with a digest

`workflow.py run` now records `source_files`: a list of `{"path", "sha256"}`
objects (one field per line in the event JSON). Events already written keep their
`source_sha256` map; they are immutable records and are not rewritten. A
foundation test checks that the new format never puts a `.py` key next to a 64-hex
value, and a Gitleaks probe of both formats shows the new one clean under the
Assignment 1 and Assignment 2 configurations.

## Decision 2: exact allowlist entries for the committed events

`assignment2/.gitleaks.toml` gains one `generic-api-key` allowlist, within its
stated policy (exact field, digest, and path together): `condition = "AND"`, the
match must equal one of eleven exact `test_api_<name>.py": "<digest>"` pairs, and the
file must be a recorder event (`planning/events/<20 digits>-<12 hex>.json`).
Negative probes show that the same field with another digest, and the same pair
outside `planning/events`, are still reported. The scanner-review report lists all
246 findings with their fingerprint fields and SHA-256 verification.

## Decision 3: the pre-commit routine covers every commit

The recorder-run helper now commits only through the routine (branch check,
`workflow.py check`, staged non-ASCII scan, staged Gitleaks scan, path check).

## Decision 4 (needs the owner): the Assignment 1 configuration

The Assignment 1 workflow scans the whole repository history with
`assignment1/.gitleaks.toml` (`--log-opts=--all`), and ADR 0005 runs the
full-history check with that configuration. That scan still reports these 246
findings, so after M5 merges, the next Assignment 1 workflow run would fail, and
the ADR 0005 full-history check fails now. The only clean fix inside the
committed-history rule is to add the same eleven exact entries, limited to
`assignment2/planning/events/`, to `assignment1/.gitleaks.toml`. That is a root-level
(Assignment 1) change, which needs the owner's approval and its own branch and PR,
merged before M5's PR. Proposed text is in the scanner-review report's pairs; it
does not loosen the written policy.

## Alternatives considered

- **Rewrite the event files or the branch history.** The branch is unpublished, but
  events are the ledger's records and must not be overwritten (AGENTS.md).
- **Allowlist `planning/events/` or all 64-hex values.** Forbidden by the
  configuration's policy; it would also hide a real key placed in an event.
- **Per-finding fingerprints in `.gitleaksignore`.** Fingerprints include commit IDs
  and line numbers, differ between history and directory scans, and would be read
  only from the repository root (a root-level file); the exact pairs are fewer
  (eleven) and work for every scan form.

## Consequences

- Staged, Assignment 2 history, and export scans with the Assignment 2
  configuration are clean.
- Until decision 4 is approved and merged, the full-history scan with the
  Assignment 1 configuration reports the 246 known findings; the PR comment must say
  so.
