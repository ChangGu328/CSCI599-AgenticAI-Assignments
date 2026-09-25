# ADR 0006: New Branches and Pull-Request-Only Main Updates

- Captured at (UTC): 2026-09-25T03:12:36.765464+00:00
- Status: accepted by explicit owner instruction.
- Relevant milestone: M0 maintenance; applies to every new stage and requirement.
- Source: [owner request](../prompts/2026-09-25T030953Z-branch-only-development.md).
- Policy branch: `docs/a1-branch-only-workflow`.
- Starting commit: `573d429bdf1e2361657ed491e1289c1adcfcaa14`.

## Decision

Create a fresh named branch for each new milestone or distinct requirement before
editing project files. Continue work within that scope on its branch, including
code, tests, configuration, documentation, and prompt/decision/evidence records.
Never commit development work on main or push any ref to remote main. Only a
reviewed GitHub pull-request merge after applicable checks may update remote main.
Refresh local main by fetch and fast-forward; never push a locally produced merge.

This policy applies immediately to the current documentation change. It supersedes
previous unrestricted push guidance for future work. Earlier direct-main commits
and immutable audit records describe historical actions and are preserved.

## Alternatives and consequences

Direct pushes, implicit push destinations, and local merge-then-push workflows
violate the owner's requirement. Use explicitly named branch pushes and record
branch/base, PR, and verification references. Keep the merge outcome in GitHub PR
metadata and CI artifacts; link it in the next work unit's evidence when needed.
Further documentation edits after merge need a new branch and PR as well.

Previously observed limits on private-repository branch protection do not grant
an exception. This change establishes instructions and a PR workflow; it does not
claim to install server-side enforcement or local push hooks. Standalone assignment
verification continues without a repository checkout or semester-root dependency.
