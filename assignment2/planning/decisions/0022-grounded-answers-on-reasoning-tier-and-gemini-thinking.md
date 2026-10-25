# ADR 0022: Grounded Answers on the Reasoning Tier; Lower Gemini Thinking

- Captured at (UTC): 2026-10-25T21:42:00.639195+00:00
- Status: accepted. Items 1 and 2 are explicit owner decisions; the details
  marked "agent interpretation" are the agent's reading of them, stated here so
  the owner can correct them.
- Relevant milestone: M3 (reopened); requirements ROUTE-02 to ROUTE-05.
- Source: [owner decisions](../prompts/2026-10-25T214048Z-m3-routing-and-latency-decisions.md).
- Supersedes, in part: [ADR 0021](0021-router-rules-fallback-and-pricing.md)
  items 1 and 2 (the research and finalize rules and `FINALIZE_SHORT_TOKENS`)
  and its ROUTE-04 risk. All other ADR 0021 decisions stand.

## Context

ADR 0021 left a grading risk: under the cost rules, a simple single-agent turn
ran entirely on Gemini, so a grader who tried only simple lookups could see one
provider. The live M3 run also showed Gemini 3.8 Flash, the fast tier, with the
slowest time to first text (6.70 s), because most of its output was thinking.

## Decision 1: grounded answers use the reasoning tier (owner)

| Call site | Rules after this ADR |
| --- | --- |
| Supervisor routing | `supervisor.fast`, unchanged (fast tier, Gemini) |
| Data Agent SQL | `data_sql.fast` and `data_sql.escalate`, unchanged |
| Research synthesis | `research.long_context` (over 12,000 context tokens, Anthropic); otherwise `research.grounded` (reasoning tier, OpenAI) |
| Summary | `summary.long_context`, unchanged (Anthropic) |
| Finalize | `finalize.long_context` (over 12,000 tokens, Anthropic); `finalize.integrate` (one or more agent results, OpenAI); `finalize.complex_direct` (no agent result, but multi-part, comparison, or multi-step wording, OpenAI); otherwise `finalize.direct` (fast tier, Gemini) |

- Fallback orders are unchanged.
- `FINALIZE_SHORT_TOKENS` is removed. The complexity signals now feed only the
  finalize rules.
- Agent interpretation:
  - "By default" keeps the existing long-context exception
    (`research.long_context`, `finalize.long_context`). It does not reduce
    provider diversity, and ADR 0003 assigns large research context to the
    long-context tier.
  - A research call with no retrieved context (for example, both retrieval and
    web search failed) still uses the reasoning tier, because it still answers
    a knowledge question.
  - "Trivial" means no agent result and none of the complexity features. A
    direct reply that is multi-part, comparative, or analytic is not trivial,
    so it uses the reasoning tier.
- Consequence: every knowledge turn in the planned M4 graph involves at least
  two companies:
  - Gemini for supervisor routing;
  - OpenAI or Anthropic for the grounded answer.

  A greeting or similar trivial turn may still run only on Gemini, and its
  reason says so.
- T-ROUTE-03 is extended to prove this over typical turn sequences. Its row in
  `TEST_PLAN.md` changes as follows.

  | | Pass criterion |
  | --- | --- |
  | Old | "At least two providers selected with no failures injected; matches the routing table" |
  | New | "At least two providers selected with no failures injected; every typical knowledge turn uses at least two providers; matches the routing table" |

## Decision 2: lower Gemini's thinking level, verified live (owner)

- Parameter: `thinking_level` on `ChatGoogleGenerativeAI`, the documented alias
  of the `reasoning_effort` field in `langchain-google-genai` 4.4.2. Confirmed
  in the installed package: the request carries
  `thinking_config.thinking_level = LOW`.
- Supported levels: Google's thinking documentation (page last updated
  2026-10-14; raw copy SHA-256
  `1b14efdcbdeacb47b3431b71d01aeb89a8f806b47be0b83f68beb609cec9da1e`) lists
  `gemini-3.8-flash` as "On (medium)" by default, supporting low, medium, and
  high. `minimal` is not supported for this model, so the only lower candidate
  is `low`. The model's LangChain profile does not list levels.
- Pre-registered acceptance, set before the live test:
  - Compare the provider default (medium) with `low` on the same prompts,
    interleaved, in two rounds.
  - Pin `low` only if both hold:
    - every quality check passes at `low` in every round;
    - the median streamed time to first text at `low` is below the default's.
  - Otherwise keep the default and ask the owner.
- Quality checks are fast-tier tasks with known answers:
  - structured routing of four requests to the expected agent;
  - a SQL query whose count is checked against a small in-memory table;
  - a non-empty greeting reply.
- Scope: one Gemini model instance serves every Gemini call. The level
  therefore also applies when Gemini is the last fallback for the other tiers.
  That is accepted as degraded-mode behavior.
- The outcome is recorded below after the test, in a new snapshot; the first
  snapshot of this ADR stays unchanged.

## Alternatives

- Keep ADR 0021's routing and only document the risk: rejected by the owner.
- Route everything except the supervisor to OpenAI: also moves the Data Agent's
  first SQL attempt and trivial replies off the cheap tier, with no rubric gain.
- `thinking_level="minimal"`: not supported by `gemini-3.8-flash`.
- Disable thinking with `thinking_budget=0`: deprecated for Gemini 3 models in
  the installed package.

## Consequences and risks

- **Cost.** Grounded answers now cost OpenAI rates ($2 input, $10 output per 1M
  tokens) instead of Gemini's ($0.75, $3.75), still cents per query.
- **Load.** OpenAI carries more load. Its rate limits and outages fall back to
  Anthropic, then Gemini, as before.
- **Latency.** The user-visible streamed answer moves to a provider with a 1.68
  s time to first text in M3, against 6.70 s for Gemini at its default.
- **Quality.** Lower thinking can reduce Gemini's routing or SQL accuracy. SQL
  validation errors still escalate to OpenAI, and the live check measures
  routing accuracy.

## Outcome

The live comparison ran at commit `ce7a0cf`
(`../evidence/m3-gemini-thinking-20261025T214924Z.json`): 28 Gemini calls in two
interleaved rounds, at an estimated cost of 0.013 USD.

| Level | Quality checks passed | Median streamed first text | Median structured call | Reasoning tokens |
| --- | --- | --- | --- | --- |
| default (medium) | 14 of 14 | 3.00 s | 2.40 s | 1,925 |
| low | 14 of 14 | 1.72 s | 1.78 s | 293 |

- Both pre-registered conditions held, so `GEMINI_THINKING_LEVEL` is pinned to
  `low` in `src/llm/providers.py`.
- The default's median time to first text in this run (3.00 s) was lower than
  the single 6.70 s reading from the first M3 live run. Network and server
  variance are large relative to a two-round sample.
- At `low`, one streamed grounded answer (round 1) still used 183 reasoning
  tokens, so the model can still think when it judges it necessary.
