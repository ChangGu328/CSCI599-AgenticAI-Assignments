# ADR 0003: Confirmed Decisions, Provider Tiers, and Deadline

- Captured at (UTC): 2026-10-25T09:55:07.664086+00:00
- Status: accepted. D1, D2, D3, D9, and the root-document part of D7 are explicit
  owner decisions. D4, D5, D6, D8, D10, and D11 are accepted by non-objection (see
  below).
- Partly superseded by [ADR 0004](0004-full-marks-over-deadline.md): the deadline
  never drives scope or process, and the D12/D13 proposals mentioned below were
  rejected. All other decisions here stand.
- Relevant milestone: M0 gate; shapes M1-M10.
- Source: [owner decisions](../prompts/2026-10-25T095507Z-owner-decisions-and-deadline.md).
- Supersedes: the open-decision status in [ADR 0002](0002-proposed-architecture.md),
  which stays unchanged as the historical proposal.

## Explicit owner decisions

| ID | Decision | Consequence |
| --- | --- | --- |
| D1 | Corpus: Python Enhancement Proposals (PEPs) at a pinned source revision | M2 fetches, verifies, and records the license (public domain or CC0, still to verify) and the revision. Header metadata feeds the Data Agent's SQLite table. |
| D2 | Providers: OpenAI, Anthropic, and Google Gemini | All three are wired into the router with tiers below. Any two still satisfy the two-provider floor if one becomes unavailable. |
| D3 | Multi-turn memory, persisted in Firestore | DEP-05 applies in full. M1 selects the implementation (LangGraph checkpointer or session transcript store). M8 must prove that state survives instance replacement. |
| D9 | Due 2026-10-27 23:59, assumed US Pacific (2026-10-28T06:59Z) | About 69 hours remained at capture. A compressed schedule is proposed in the implementation plan, Section 7. |
| D7 (part) | Root `README.md` and root `AGENTS.md` may be updated | Done on a separate branch so that Assignment 2 commits stay inside `assignment2/`. The root CI workflow part of D7 remains open. |

## Provider tiers (from D2)

| Tier | Primary | Fallback order | Used for | Rationale (handout Section 3.2 roles) |
| --- | --- | --- | --- | --- |
| Fast, low-cost | Gemini Flash | OpenAI, Anthropic | Supervisor routing, Data Agent SQL, short lookups, single-result finalize | "Fast, cost-sensitive generation" |
| Reasoning | OpenAI GPT | Anthropic, Gemini | Multi-step research synthesis, multi-agent finalize, SQL escalation after a validation error | "Frontier reasoning/synthesis baseline" |
| Long context | Anthropic Claude Sonnet | OpenAI, Gemini | Whole-document summaries, research context over the size threshold | "Long-context synthesis and structured extraction" |

- Embeddings: OpenAI `text-embedding-3-small`. RAGAS judge: an OpenAI model.
  Neither counts toward the provider floor.
- Exact model IDs are verified by one bounded live call each in M1, then pinned.
- A normal multi-agent turn touches at least two providers. The evaluation must
  show all three handling real calls under normal conditions.

## Accepted by non-objection

The agent stated that it would follow the recommended defaults unless the owner
objected, and the owner did not object. These are therefore accepted, but they
were not explicitly confirmed:

- D4: embedded Chroma baked into the image.
- D5: MCP sharing through Tavily.
- D6: Secret Manager for credentials.
- D8: an early Cloud Run SSE probe.
- D10: no fourth agent for now.
- D11: region `us-west2`.

D6, D8, and D11 are reconfirmed before the first cloud action.

## Consequences and risks

- **Schedule risk is now the largest grading risk.** About 69 hours remain for
  eleven milestones. Assignment 1 took about three weeks under the same process.
  The plan keeps every rubric check and proposes a compressed schedule and lighter
  ceremony (D12, D13). Those proposals need the owner's confirmation because they
  change milestone sequencing and gates.
- Three providers mean three keys, three model-ID verifications, and three sets of
  rate limits. The benefit is a stronger provider comparison in
  `docs/evaluation.md`.
- Firestore adds a GCP setup step and a live durability test. It is the
  implementation with the most new work, so M1 must settle its approach first.
