# ADR 0036: Model Routes: API Keys Only, No NVIDIA NIM, the Claude API Preferred

- Captured at (UTC): 2026-11-21T04:01:48Z
- Status: accepted; owner decision, relayed from a side session. It replaces
  items 2 and 3 of ADR 0006; the other items of ADR 0006 stay in force.
- Milestone: M1 (spike A-3; check T-LLM-01) and M3 (the model factory;
  checks T-LLM-02 and T-LLM-03).
- Source: [owner's decision, relayed](../prompts/2026-11-21T035928Z-owner-adopts-config-driven-model-routes-and-prefers-claude-relayed.md);
  ADR 0006; requirements LLM-01 to LLM-06.

## Context

ADR 0006 (adopted by ADR 0015) set the five model routes in the handout's
order and chose as primary the first of routes 2 to 4 that passes the A-3 gate
and can sustain the evaluation run. The owner has since decided, in a side
session forked from this conversation: every route uses an API key, the
ChatGPT sign-in route is not used, the NVIDIA NIM route is excluded, and the
Claude API is preferred; the model factory of M3 is configuration-driven, with
named routes and one adapter per protocol family. Requirement LLM-02 (should,
README) asks that providers be chosen in the course priority order and that the
README name why any higher-priority option was not used.

## Decision

The owner decided (items 1 to 3); items 4 to 6 are the agent's reading of that
decision:

1. Routes and outcomes, in the handout's order, each stated in the README and
   on one slide:
   1. ChatGPT Edu sign-in: not used, also not probed locally: the owner uses API
      keys only, and the hosted services cannot run the sign-in flow (ADR
      0006).
   2. NVIDIA NIM: not used, by the owner's decision. The README reason also
      cites the handout's own facts (LLM-03): its developer endpoints are free
      for prototyping only, carry no licence for production use, and change
      their models and quotas; its rate limit is not published.
   3. Gemini API: measured in the A-3 bake-off as the fallback candidate.
   4. Claude API: preferred by the owner and measured in the A-3 bake-off as
      the primary candidate.
   5. Local models: not used for the agent (unchanged).
2. Every route authenticates with an API key read from a named environment
   variable; no sign-in profile or OAuth token serves a route.
3. The model factory of M3 follows the configuration-driven design that the
   owner adopted (the prompt record names it); this record changes only the
   routes and the choice of primary and fallback.
4. Primary and fallback, replacing ADR 0006 item 3's choice: the primary is a
   Claude API candidate that passes the A-3 gate (at least 48 of 50 cases end
   with a schema-valid tool call or structured output within 2 attempts) and
   sustains the logged rate; among passing Claude candidates the owner picks the
   model after seeing the results and the cost per case. The fallback is a
   passing Gemini candidate. If no Claude candidate passes, a passing Gemini
   candidate is primary and the record states the measured reason; if neither
   route passes, the application reports the provider as a degraded
   dependency. The record that pins the models (check T-LLM-01) states the
   measured results of both routes, so the README reason for preferring route 4
   over route 3 rests on measurements as well as on the owner's preference.
5. The A-3 bake-off drops its two NIM candidates and adds Claude candidates
   through the official `anthropic` SDK; the client receives the key from the
   configured variable explicitly, so the SDK never falls back to a sign-in
   profile, and the bake-off sends no server-side fallback, so no other model
   answers for a candidate. The `spike` dependency group gains `anthropic` and
   loses `openai`, which only the NIM candidates used; that lock change goes
   through a small branch and pull request of its own (plan Section 11.3).
6. The spend cap of ADR 0006 item 5 stays USD 45 until the owner changes it;
   the Claude part of the bake-off waits for its own cost report and the
   owner's go-ahead.

## Alternatives

- Keep ADR 0006 as it was: NIM first, then Gemini, with the Claude API only if
  both fail. The owner chose otherwise.
- Prefer the Claude API without measuring Gemini: the README could then give
  only a preference as the reason for passing over a higher-priority route,
  which a literal reading of LLM-02 may mark down.

## Consequences

- Grading risk: low to medium under LLM-02, a should requirement. Routes 1 and
  2 have stated reasons (the owner's decision and the handout's own facts on
  NIM). Route 3 is measured beside route 4; if both pass with similar results,
  the reason for choosing route 4 over route 3 is the owner's preference and
  the measured cost and latency, which the README must state plainly. The paid
  route raises the cost that the evaluation report shows (LLM-05 stays about
  Gemini billing).
- Technical risk: low. The Claude API needs its own key and SDK; forced tool
  choice is not available on the larger current models, so the bake-off uses
  automatic tool choice with strict tool schemas and structured outputs, and
  it checks for a refusal before reading content. The cost of the bake-off
  rises with the Claude candidates; the harness refuses any paid candidate
  whose worst case exceeds the approved spend.
