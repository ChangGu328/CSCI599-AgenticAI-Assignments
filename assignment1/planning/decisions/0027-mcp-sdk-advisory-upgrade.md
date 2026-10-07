# ADR 0027: Patch the MCP TypeScript SDK Advisory

- Status: accepted by the owner. The owner chose the agent's recommended option.
- Owner prompt: [CI advisory upgrade and rerun](../prompts/2026-10-07T011446Z-ci-advisory-upgrade-and-rerun.md).
- Decision snapshot: [SDK advisory decision](../evidence/sdk-advisory-decision-20261007.json).
- Branch: `feat/a1-la-travel-notes` (PR #18), after the ADR 0026 work.
- Requirements: SEC-01, QUALITY-01, DEPLOY-01, LIVE-01.

## Context

CI runs `npm audit --omit=dev` on the locked Node environment. Advisory
GHSA-6qxp-vccf-f47h (high) was published on 2026-10-06 at 15:35:44 UTC:
- it affects `@modelcontextprotocol/sdk` from 1.12.0 up to, but not including, 1.31.0;
- the issue is that an OAuth client could send credentials to an authorization server
  that the MCP server chooses.

The lockfile held 1.30.1 as a transitive dependency of
`@modelcontextprotocol/server-filesystem@2026.8.31` and `open-meteo-mcp-server@2.5.0`.
Both declare `^1.30.0`. Every CI run on PR #18 failed only at this audit step. PR #17
had passed the same check before the advisory existed.

Both Node packages use the SDK only as stdio MCP servers, and a search of their entry
points finds no OAuth client use. The live deployment is therefore not exposed. The
security gate still fails, and the deployed image contains the flagged version.

## Decision

1. Add an npm `overrides` entry that pins `@modelcontextprotocol/sdk` to 1.31.0, the
   first patched version, and regenerate `package-lock.json` with the pinned npm.
   - The two server packages and every other direct dependency keep their versions.
   - The override keeps a later `npm install` from resolving to a different SDK
     release unnoticed.
   - Remove the override when both server packages require a patched SDK.
2. `package.json` and `package-lock.json` are frozen inputs (ADR 0013), so rerun:
   - the development and regression suites;
   - a new freeze, and a fresh independently authored held-out suite executed once;
   - native M5 acceptance;
   - an M5C image rebuild with smoke and full container acceptance;
   - a `deploy.sh` redeployment and live acceptance.

## Alternatives

- **Latest 1.32.1.** It also falls within both packages' ranges, but brings more
  upstream change than the fix needs.
- **Upgrade with offline checks only.** This breaks the freeze rule and leaves the live
  image different from the repository.
- **A CI exception for the advisory.** This would be accurate for our usage, but it
  weakens a security gate.

## Consequences

- The release image's Node dependencies change, so the release identity moves to a
  new image digest and Cloud Run revision.
- The ADR 0026 reports remain valid for their own frozen inputs. They are superseded
  as release evidence by this rerun.
- `npm audit --omit=dev` must report no vulnerabilities before the PR can merge.
