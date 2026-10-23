# Fix All Medium and Low Audit Findings

- Capture time (UTC): 2026-10-01T07:14:51Z.
- Source: owner chat instruction in an interactive Claude Code session.
- Acting agent: Claude Code with Claude Opus 5.5 (`claude-opus-5-5`).
- Capture mode: faithful English translation of Chinese; not a verbatim English quote.
- Branch: `fix/a1-audit-medium-low` from `origin/main` at
  `5100ddbdc345d4c01f6499213d4f0f4560e873bd` (merged PR #12).
- Requirements: MCP-01, ERR-01, AGENT-01, AGENT-03, LIVE-01, DOC-02, QUALITY-01,
  DEPLOY-01, DEPLOY-02, OWNER-05, OWNER-09.

## Owner instruction (English translation)

Ignore H3 and H4 for now; I will complete them before submitting the assignment.
Fix all of the medium-priority and low-priority problems.

## Scope and agent interpretation

- Owner decisions: H3 (process log narrative) and H4 (README submission rewrite)
  stay with the owner. Fix every medium and low finding.
- Agent interpretation, not owner wording: "medium and low" covers audit findings
  M1-M6 and L1-L5 in [the cross-audit](../evidence/cross-audit-20260930.json), plus
  the PR #12 review items rated medium or low in
  [the review record](../evidence/pr12-review-20261001.json). That includes the two
  consequences that were accepted and documented then (answers past the model
  timeout; transcript growth) and the five deferred low items.
- M1 (exact Node pin) and M4 (memory headroom) concern the container image and
  Cloud Run settings. Containerization is milestone M5C, which the owner has not
  started. They are addressed by clearer startup diagnostics and binding
  deployment requirements in `../../../CLAUDE.md` and the README, not by a Dockerfile.
- The owner's removal of output and call budgets (ADR 0020) stands. Fixes may use
  the turn deadline but must not reintroduce output-token or call-count limits.
- Verification follows ADR 0013 for runtime changes, with offline checks and a
  standalone copy. Not requested: container or GCP work, `.env` edits, pushing,
  pull requests, or merging; the agent asks before outward-facing actions.
