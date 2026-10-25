# ADR 0002: Proposed Architecture and Open Owner Decisions

- Captured at (UTC): 2026-10-25T08:16:24.117940+00:00
- Status: proposed by the agent; not yet confirmed by the owner.
- Relevant milestone: M0 gate; shapes M1-M10.
- Source: [owner request](../prompts/2026-10-25T081624Z-start-a2-planning.md) and
  the handout inputs in `../evidence/a2-source-inputs-20261025.json`.
- Details: [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) Sections 3 and 4.

## Context

The handout fixes the hard constraints:

- a LangGraph supervisor or hierarchical graph;
- at least three specialized agents with distinct tools and prompts;
- RAG over Chroma or Pinecone with RAGAS;
- Tavily Remote MCP for live knowledge;
- at least two different LLM providers with inspectable routing;
- FastAPI SSE with a vanilla frontend;
- Cloud Run, with durable state if the design claims it.

Several choices remain open. Assignment 1 showed that graders apply rubric
clauses literally and run natural tasks implied by the handout's recommended
setup. Each proposal below therefore prefers the instructor's reference path
unless another option lowers grading risk.

## Proposed decisions

| ID | Proposal | Main reason |
| --- | --- | --- |
| A1 | Supervisor pattern in LangGraph | Canonical and the simplest to prove correct; hierarchical earns nothing extra |
| A2 | Workers: Research (corpus search plus Tavily), Summary (whole-document fetch plus Tavily search), Data (read-only SQL over corpus metadata) | Distinct tools and prompts, one coherent domain; mirrors the instructor's reference roles |
| A3 | Hybrid cost and capability router as a rule table over state signals, with health-based fallback and an `llm_route` event per call | Inspectable, deterministic, and testable; varies providers under normal conditions |
| A4 | Section-aware chunking, OpenAI `text-embedding-3-small`, embedded Chroma baked into the image, top-k retrieval, LCEL augmentation with numbered chunk citations | Reference path; no extra service or key |
| A5 | MCP sharing through `tavily_search`, bound to the Research and Summary agents | Reference path for criterion 6; same tool name satisfies the literal clause |
| A6 | Every dependency degrades and reports in every phase; startup makes no network call that can stop the app | Direct fix for the Assignment 1 startup deduction |
| A7 | Native local acceptance, then container, then Cloud Run | Proven Assignment 1 sequence |

## Open owner decisions

D1 corpus; D2 provider set and available keys; D3 multi-turn state with Firestore
or stateless; D4 Chroma or Pinecone; D5 MCP sharing or A2A; D6 Secret Manager or
`--set-env-vars`; D7 root-level CI and root document updates; D8 early Cloud Run
SSE spike; D9 due date; D10 optional fourth agent; D11 region. Recommendations and
risks are in the implementation plan, Section 4.

## Consequences

- No application code, provider call, cloud action, or spending happens until the
  owner confirms the relevant decisions. M1 starts only after D1, D2, D3, and D7
  are settled.
- Confirmation or amendment will be recorded as a new prompt record and a
  superseding ADR. This file stays as the historical proposal.
