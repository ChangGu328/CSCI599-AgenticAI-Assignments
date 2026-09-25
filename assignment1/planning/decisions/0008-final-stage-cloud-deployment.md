# ADR 0008: Complete Local Development Before Final-Stage GCP Deployment

- Captured at (UTC): 2026-09-25T06:42:41.372391+00:00
- Status: accepted owner scheduling decision; milestone mapping is the agent's implementation of that decision.
- Source: [owner clarification](../prompts/2026-09-25T064117Z-cloud-at-final-stage.md).
- Milestones: M1-M7; requirements: OWNER-07 through OWNER-10, DEPLOY-01 through DEPLOY-04, LIVE-01, MEM-02 through MEM-04, SUB-03.
- Branch: `docs/a1-final-cloud-stage`.
- Dependency branch and starting revision: `a1/m1-compatibility` at `404a55d09073f622678f5412422f1c458398e52b`.
- Supersedes: cloud scheduling and the cloud completion gate in ADR 0007 and the initial M1/M2 plan; compatibility selections remain unchanged.

## Context

The owner has not created a GCP project. After initially deferring cloud deployment
until local operation, the owner clarified that deployment belongs at the end of
the project. This replaces the earlier M1 cloud preflight and M2 early-deployment
schedule. Existing successful compatibility evidence is sufficient to review M1
under a compatibility-only gate. Moving a gate does not make its checks pass.

## Decision

1. M1 covers pinned dependencies, genuine local and remote MCP, integrated model
   tool calling, native memory, quality checks, and standalone reproduction.
2. M2 implements and verifies the local HTTP agent, native session memory, and
   non-root container. M3 integrates all three genuine MCP servers; M4 evaluates
   semantic/no-tool/chained behavior; M5 verifies failures, safety, and the complete
   local application and container. Local execution can use OpenAI and Tavily.
3. M6 begins only after M2-M5 have actual acceptance evidence. It owns GCP project
   creation/selection, billing and education-credit verification, required APIs,
   IAM roles, region and public-access readiness, initial deployment, and final
   live release validation. Recheck current cloud prerequisites at that time.
4. M7 completes accurate English documentation and the standalone submission using
   M6's real release evidence. Documentation and factual process records continue
   throughout development; final packaging follows the live test results.
5. Cloud checks remain pending. Do not request GCP project configuration as an M1
   blocker or perform cloud account/project operations during this work unit.
   Future cloud operations must remain within the authorized deployment scope.
6. Preserve prior prompts, ADRs, failed attempts, and in-progress events unchanged.
   Add a versioned plan snapshot, a new M1 completion report, and append-only events
   that explicitly identify the revised acceptance criteria.

## Alternatives

Keeping cloud readiness in M1 would block local progress despite the owner's new
instruction. Deploying immediately after minimal M2 operation follows the earlier,
less-specific message but conflicts with the latest final-stage instruction.
Removing Cloud Run entirely would fail the handout's required live deployment and
is not an accepted alternative.

## Consequences and acceptance

No rubric requirement or weight is removed. The release still requires a real
unauthenticated Cloud Run URL, three genuine MCP servers, native memory, reasonable
unfamiliar queries, failure handling, cost disclosure, and availability through
grading. Local passes never substitute for live cloud results. Cloud integration
issues will be discovered in M6; reserve time for fixes and repeat affected tests
before packaging. Local container verification reduces some deployment uncertainty.

M1 can complete only against the revised gates with the existing successful
compatibility and verification reports. Production HTTP, semantic tool selection,
custom SQLite MCP, container runtime, and live cloud behavior remain future work.
This scheduling change does not implement M2. Start M2 on a fresh branch when that
stage is entered.

## Evidence

- [Immutable old/new plan and decision snapshot](../evidence/local-first-plan-revision-20260925.json).
- [Configured model and remote MCP verification](../evidence/m1-configured-provider-verification-20260925.json).
- [Offline MCP and native memory](../evidence/m1-offline-local-20260925.json).
- [Dependencies and lockfiles](../evidence/m1-dependency-verification.json).
- [Standalone reproduction](../evidence/m1-standalone-verification-20260925.json).
