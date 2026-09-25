# ADR 0004: Agent-Assisted Development with Verifiable Safety Gates

- Date: 2026-09-24
- Status: accepted
- Related milestone: M0 maintenance; applies to M1-M7

## Context

The owner requested another configuration and ignore-policy audit before beginning
the next milestone. The development principle is to use agent coding to accelerate
implementation and deployment while preserving traceability, reproducibility,
code quality, and security. Assignment 1 must remain standalone and English-only.

The audit found missing credential, private-state, raw-output, and database-sidecar
ignore patterns. CI could also upload raw evidence after a failed content check.
Previously recorded verification is retained as historical evidence of its own scope.

## Decision

Use agents for scoped implementation, independent reviews, test execution, and
automation, with explicit file ownership and an integration review. Retain small
reviewed commits, command metadata, immutable English evidence, and append-only
decision/change events. Do not record hidden model reasoning or raw private chats.

Mirror complete Git exclusions in the root and assignment, maintain separate Docker
and Cloud upload rules, and regression-test both excluded paths and retained
deliverables. Check indexed blobs as well as the working tree. Add command source
hashes and Git dirty state for work performed before a commit.

Use Gitleaks 8.30.1 with verified release checksums for history and export scanning.
CI may upload only validated JSON evidence from a new export directory after its
separate scan passes. Keep raw command streams out of committed process records.

## Alternatives considered

- Relying on private visibility and ignore rules alone does not check content or
  already-tracked files.
- Uploading the entire planning directory on failure can retain the material that
  validation rejected.
- Requiring a cloud service or paid repository upgrade for foundation development
  is unnecessary. Existing local checks and Actions provide useful evidence now.
- Recording every agent conversation produces unnecessary private data and noise;
  reviewed English decisions and observable results provide a smaller useful record.

## Consequences and limits

Git is required to run real ignore-matcher tests, but a Git checkout and parent files
are not required for standalone assignment checks. Gitleaks is an optional local
security tool and a mandatory CI gate, not an application dependency. Pattern scans
are incomplete and do not replace review. Docker build verification and runtime
security remain future milestone work.

The private repository's account plan does not currently allow branch protection,
according to the API response. No account or visibility change is made. The workflow
documents this limit rather than claiming that GitHub enforces required checks.

See [the safety workflow](../REPOSITORY_SAFETY.md) and
[the audit evidence](../evidence/repository-safety-audit.json) for procedures,
verification scope, and observed limitations.
