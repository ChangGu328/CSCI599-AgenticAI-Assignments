# ADR 0035: The Owner's Decisions for the Live M1 Spikes

- Captured at (UTC): 2026-11-21T03:13:58Z
- Status: accepted; owner decision, in answer to the agent's questions.
- Milestone: M1 (spikes A-4 and A-3; checks T-DEP-01 and T-LLM-01).
- Source: [owner's answers](../prompts/2026-11-21T012312Z-owner-allows-agent-generated-db-passwords-and-gemini-spend-up-to-usd-3.md);
  [approval of the spike resources](../prompts/2026-11-20T223446Z-owner-approves-m1-spike-resources-new-project.md);
  `AGENTS.md` (Owner-only actions; Cost rule); ADR 0006 (spend cap).

## Context

`AGENTS.md` lists creating, entering or rotating secrets and passwords among
the owner-only actions. The deploy script of spike A-4 generates three
database passwords for the spike's roles (`migrate`, `desk_rw` and `gate_rw`)
and stores them in Secret Manager. The bake-off of spike A-3, as the plan's
measurement needs it, can cost more than the owner's first approval of paid
model calls (about 100 Gemini calls, below USD 0.20): about 500 calls, with an
expected cost of USD 0.27 to 0.52 and a worst case of USD 2.78. The agent put
both questions to the owner.

## Decision

The owner decided:

1. The agent runs the live deploy step of spike A-4 that generates the three
   database passwords, stores them only in Secret Manager, never displays them,
   and deletes them at teardown. This is an exception to the owner-only rule
   for these three passwords only. It covers no other secret, key or account,
   and no secret of the application that later milestones build.
2. The Gemini part of the A-3 bake-off may spend up to USD 3, for both Gemini
   models that the plan's measurement needs, inside the USD 45 cap of ADR
   0006. The bake-off harness holds the approved spend as a setting and refuses
   a paid candidate whose worst case exceeds what is left of it.

What the approval of the spike resources set stays in force: the listed
resources, their lifetime of at most 48 hours, and the stop at USD 5 of cloud
spend.

## Alternatives

- The owner runs the deploy personally: the same result, later, with the owner
  handling a terminal step that generates values nobody needs to see.
- One Gemini model up to USD 2, or no Gemini measurement: the fallback route of
  check T-LLM-01 would have one candidate or none.

## Consequences

- Grading risk: none.
- Technical risk: low. The passwords exist only in Secret Manager and in the
  database for the spike's lifetime, and the teardown removes both. The worst
  case of the model spend is USD 2.78, against an approval of USD 3 and a cap
  of USD 45; nothing has been spent so far.
