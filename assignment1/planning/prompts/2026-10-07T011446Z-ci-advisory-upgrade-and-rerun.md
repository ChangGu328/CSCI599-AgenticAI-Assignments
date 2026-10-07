# CI Advisory Failure: Upgrade the MCP SDK and Rerun Everything

- Capture time (UTC): 2026-10-07T01:14:46Z, before any change.
- Source: owner chat message plus the owner's answer to the agent's multiple-choice
  question in an interactive Claude Code session.
- Acting agent: Claude Code with Claude Opus 5.5 (`claude-opus-5-5`).
- Capture mode: faithful English translation of the Chinese message. The option label
  is quoted exactly, because the owner selected it in English.
- Branch: `feat/a1-la-travel-notes` at `4250a18` (PR #18).
- Milestone: the ADR 0026 change before M7. Requirements: SEC-01, QUALITY-01, DEPLOY-01,
  LIVE-01.

## Owner message (English translation)

Continue, but I see that CI did not pass.

## Agent diagnosis

- All four CI runs on PR #18 failed only in the step "Audit locked dependency
  environment". pip-audit found no known vulnerabilities. `npm audit --omit=dev` exited
  with code 1.
- The cause is advisory GHSA-6qxp-vccf-f47h (high): "MCP TypeScript SDK: OAuth client
  could send credentials to an authorization server chosen by the MCP server".
  - It affects `@modelcontextprotocol/sdk` from 1.12.0 up to, but not including, 1.31.0.
  - It was published on 2026-10-06 at 15:35:44 UTC, after PR #17 merged.
  - The locked 1.30.1 is a transitive dependency of both Node MCP servers, and both
    declare `^1.30.0`.
- PR #18 did not change `package.json` or `package-lock.json`, so `main` fails the
  same check.
- The two Node servers run the SDK only as stdio servers. A search of their entry
  points found no OAuth client use, so the deployment is not exposed. The gate fails
  regardless.

## Owner decision

The owner selected "Upgrade + full rerun (Recommended)", which the agent had described
as follows:
- a lockfile-only upgrade to the first patched version, 1.31.0, on the current PR;
- because the lockfile is frozen, a rerun of the full chain: development, freeze, new
  held-out, native M5, container, redeployment, and live checks;
- about 90 paid model calls and one Cloud Build.

Rejected options:
- upgrading to the latest 1.32.1;
- upgrading without a paid rerun;
- adding a CI exception for the advisory.

## Effect

- `@modelcontextprotocol/sdk` is pinned to 1.31.0 through an npm override, and the
  lockfile is regenerated. The two server packages keep their versions.
- The full ADR 0013 cycle, native M5, the container gates, a `deploy.sh` redeployment,
  and live acceptance are authorized and rerun.
- The output-budget verifier was not part of the selected chain and is not rerun.
- The authorization still covers pushing to PR #18 only. A merge is not authorized,
  and deleting the superseded revision `csci599-a1-00002-g5r` was not requested.
