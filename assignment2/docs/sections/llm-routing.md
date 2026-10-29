# LLM Routing

Working notes from M3, superseded by `docs/architecture.md` Section 5, which holds the
same tables. Some prose below is from planning time: the graph it calls "planned" was
built in M4, corpus chunks are 1,600 characters with a 200-character overlap
(architecture Section 7.6), and the prices were re-verified on 2026-10-28
(`planning/evidence/m9b-pricing-verification-20261028.json`).

This section documents the multi-provider router in `src/llm/`. It is the source
for the routing table in `docs/architecture.md` (M10). The tables between the
`<!-- ...:begin -->` and `<!-- ...:end -->` markers are compared with the code by
`tests/app/test_llm_routing_doc.py` (check T-DOC-04). If a rule, tier, threshold,
or price changes in the code and not here, that test fails.

## 1. Approach: hybrid, cost and capability

The router is **hybrid**. Each LLM call site has an ordered list of rules over
signals read from graph state. The first matching rule picks a tier:

- **cost-based** rules send short structured work (supervisor routing, the first
  SQL attempt) to the cheapest fast model;
- **capability-based** rules send grounded research answers, SQL repairs,
  summaries, and long-context work to a stronger model;
- **hybrid** rules (the final answer) use the reasoning tier whenever the answer
  integrates agent results or the question is multi-part or analytic, and keep
  only a trivial direct reply, such as a greeting, on the fast tier;
- the **fallback** rule moves to the next healthy provider when the chosen one is
  unavailable or fails.

Three companies are wired in: OpenAI, Anthropic, and Google. Under normal
conditions different signals select different companies (Section 3), and every
typical knowledge turn involves at least two of them (ADR 0022), so the router
does not always pick the same provider. Every call produces a
`RouteDecision` with the provider, exact model ID, dimension, rule, signals,
candidates, and a plain-language reason (Section 6). M4 emits it as an
`llm_route` trace event before the call, and the UI shows it per turn (M5).

## 2. Providers and tiers

The tiers come from ADR 0003 and the handout's provider roles (Section 3.2).

<!-- routing-tiers:begin -->
| Tier | Primary | Fallback order |
| --- | --- | --- |
| fast | Google Gemini `gemini-3.8-flash` | OpenAI `gpt-6-sol`, then Anthropic `claude-sonnet-5-5` |
| reasoning | OpenAI `gpt-6-sol` | Anthropic `claude-sonnet-5-5`, then Google Gemini `gemini-3.8-flash` |
| long_context | Anthropic `claude-sonnet-5-5` | OpenAI `gpt-6-sol`, then Google Gemini `gemini-3.8-flash` |
<!-- routing-tiers:end -->

Why each provider holds its tier:

- **Fast: Gemini 3.8 Flash.** It costs $0.75 input and $3.75 output per million
  tokens, against $2 and $10 for the other two (Section 7), and serves the
  handout's "fast, cost-sensitive generation" role. It handles short structured
  work (supervisor routing, the first SQL attempt) and trivial direct replies,
  at a lowered thinking level (Section 8).
- **Reasoning: OpenAI gpt-6-sol.** It is the "frontier reasoning and synthesis
  baseline" role: grounded research answers with citations, the final answer that
  integrates agent results, and repairing failed SQL.
- **Long context: Anthropic Claude Sonnet 5.5.** It serves the "long-context
  synthesis and structured extraction" role: whole-document and web-page summaries,
  and research or final answers whose context passes the long-context threshold. Its
  full 1M-token context is billed at the standard rate, while gpt-6-sol charges more
  above 272K input tokens; at the 12,000-token threshold where the long-context rules
  fire, both cost $2 and $10 per million tokens (Section 7), so that price step
  matters only for much larger inputs. Its time to first text in M1 (0.71 s, against
  2.50 s for Gemini and 2.57 s for OpenAI) comes from one short probe per provider, not
  from long streamed summaries.

What the measured provider comparison shows (`docs/evaluation.md`, Section 2, and Section 3 for the routing in real turns: the same 25 questions, with
every call site forced to one provider, measured on the final build on 2026-10-29):

- The routed system scores within about 0.01 of an all-OpenAI system on faithfulness,
  answer relevance, and context recall, 0.054 higher on context precision, at about
  24 percent lower cost per query ($0.0234 against $0.0306), because the supervisor's
  calls run on Gemini while grounded answers stay on OpenAI.
- An all-Gemini system costs less than half as much ($0.0108) but has the lowest
  faithfulness (0.831) and context recall (0.877), which is consistent with keeping
  grounded synthesis off the fast tier.
- An all-Anthropic system has about the routed system's faithfulness (0.906) but the
  lowest answer relevance (0.770), at about 2.3 times the routed cost ($0.0545),
  which is consistent with limiting Anthropic to the long-context roles rather than
  every call.
- The comparison does not measure the long-context tier itself: in the routed run the
  frozen set sent every question to the Research Agent and no context passed the
  threshold, so Anthropic answered no call. In the live turns Anthropic answered 39
  calls, from `summary.long_context` and `research.long_context`, all on the provider
  their rule chose.

All three exact model IDs were verified with live calls in M1
(`planning/evidence/m1-online-probes-20261025.json`) and are pinned in
`src/config.py` and `.env.example`.

## 3. Routing table

Rules are evaluated top to bottom within a call site; the first match wins, and
the last rule of each call site always matches.

<!-- routing-rules:begin -->
| Rule | Call site | Condition | Tier | Primary | Fallback order | Dimension |
| --- | --- | --- | --- | --- | --- | --- |
| `supervisor.fast` | Supervisor routing | Always (short structured routing output) | fast | Google Gemini | OpenAI, then Anthropic | cost |
| `data_sql.escalate` | Data Agent SQL | sql_error_count >= 1 | reasoning | OpenAI | Anthropic, then Google Gemini | capability |
| `data_sql.fast` | Data Agent SQL | Otherwise (first SQL attempt) | fast | Google Gemini | OpenAI, then Anthropic | cost |
| `research.long_context` | Research synthesis | context_tokens > 12000 | long_context | Anthropic | OpenAI, then Google Gemini | capability |
| `research.grounded` | Research synthesis | Otherwise (grounded synthesis at or under the long-context threshold) | reasoning | OpenAI | Anthropic, then Google Gemini | capability |
| `summary.long_context` | Summary | Always (whole-document summaries) | long_context | Anthropic | OpenAI, then Google Gemini | capability |
| `finalize.long_context` | Finalize | context_tokens > 12000 | long_context | Anthropic | OpenAI, then Google Gemini | hybrid |
| `finalize.integrate` | Finalize | agent_result_count >= 1 | reasoning | OpenAI | Anthropic, then Google Gemini | hybrid |
| `finalize.complex_direct` | Finalize | No agent result, but part_count >= 2, or comparison wording, or multi-step wording | reasoning | OpenAI | Anthropic, then Google Gemini | hybrid |
| `finalize.direct` | Finalize | Otherwise (no agent result and a single simple query, such as a greeting) | fast | Google Gemini | OpenAI, then Anthropic | hybrid |
| `fallback.next_healthy` | Any call | Primary not configured, circuit open, or context window too small; or the attempt failed (provider error, timeout, refusal, empty or invalid output) | same tier | - | Next healthy provider in the tier's fixed order | fallback |
<!-- routing-rules:end -->

What this means for typical turns in the planned M4 graph, with no failures (the
graph itself is built in M4). T-ROUTE-03 checks these sequences.

| Turn | Calls and providers | Companies |
| --- | --- | --- |
| A corpus question | supervisor.fast (Gemini), research.grounded (OpenAI), finalize.integrate (OpenAI) | 2 |
| A current-events question with web results | supervisor.fast (Gemini), research.grounded (OpenAI), finalize.integrate (OpenAI) | 2 |
| Research over extracted full web pages | supervisor.fast (Gemini), research.long_context (Anthropic), finalize.integrate (OpenAI) | 3 |
| "Summarize PEP 8" | supervisor.fast (Gemini), summary.long_context (Anthropic), finalize.integrate (OpenAI) | 3 |
| A counting question | supervisor.fast (Gemini), data_sql.fast (Gemini), finalize.integrate (OpenAI) | 2 |
| A counting question with one SQL repair | supervisor.fast (Gemini), data_sql.fast (Gemini), data_sql.escalate (OpenAI), finalize.integrate (OpenAI) | 2 |
| A research-plus-summary question | supervisor.fast (Gemini), research.grounded (OpenAI), summary.long_context (Anthropic), finalize.integrate (OpenAI) | 3 |
| A greeting | supervisor.fast (Gemini), finalize.direct (Gemini) | 1 (trivial reply) |

Every knowledge turn involves at least two companies. Only a trivial reply, such
as a greeting, stays on the fast tier alone, and its reason says so.

## 4. Signals

Signals are computed by the builder functions in `src/llm/signals.py` from values
held in graph state: the user query, the retrieved context, the agent results,
the Data Agent's SQL error count, and the document text. They need no network or
tokenizer download.

| Signal | Meaning | How it is computed |
| --- | --- | --- |
| `input_tokens` | Estimated prompt size of the call | Characters / 4 over the actual messages (the executor fills it) |
| `context_tokens` | Retrieved context, the SQL schema, or the agent results to integrate | Characters / 4 |
| `document_tokens` | Size of the document to summarize | Characters / 4 |
| `part_count` | Question parts in the query (finalize only) | The largest of: question marks, list items, and 1 + questions joined by "and", "also", "then", a comma, or a semicolon before a question word |
| `comparison` | Comparison wording (finalize only) | compare, comparison, contrast, versus, vs, difference(s) between, differ(s) from, trade-off(s), pros and cons, similarity, better than, worse than |
| `multi_step` | Multi-step or analytic wording (finalize only) | step by step, walk (me) through, in detail, implication(s), analyze, analysis, evaluate, evolution, evolved, history of, over time, timeline, reason about, justify, derive |
| `sql_error_count` | Earlier SQL attempts that failed validation | Counted by the Data Agent |
| `agent_result_count` | Agent results the final answer integrates | Length of the agent results list |

Token counts are estimates and are labeled `"token_estimate": "chars/4"` in every
decision. Billing and cost use the provider-reported usage instead (Section 7).

## 5. Thresholds

<!-- routing-thresholds:begin -->
| Threshold | Value (estimated tokens or count) |
| --- | --- |
| `LONG_CONTEXT_TOKENS` | 12,000 |
| `COMPLEX_PART_COUNT` | 2 |
| `SQL_ESCALATE_AFTER_ERRORS` | 1 |
| `OUTPUT_RESERVE_TOKENS` | 8,192 |
<!-- routing-thresholds:end -->

- `LONG_CONTEXT_TOKENS` is well above an ordinary research context: five corpus
  chunks of about 1,200 characters plus five web results come to roughly 3,000
  to 4,000 tokens. Context only exceeds it when the research step pulls full web
  pages or many documents, which is when long-context synthesis pays off. A
  whole PEP can exceed it on its own.
- `COMPLEX_PART_COUNT` of 2 means any second question part makes a direct reply
  non-trivial, so it uses the reasoning tier.
- One failed SQL validation is enough to escalate. Retrying the same cheap model
  on the same error rarely helps.
- `OUTPUT_RESERVE_TOKENS` keeps room for the answer when checking a model's
  context window. It is not an output cap: no call limits its output below the
  model's own maximum.

ADR 0021 records these values and the alternatives considered; ADR 0022 removed
`FINALIZE_SHORT_TOKENS` when grounded answers moved to the reasoning tier.

## 6. Fallback, circuit breaker, and timeouts

`LLMExecutor` (`src/llm/executor.py`) runs every routed call:

1. It asks the pure router for a decision and hands the decision to the caller
   before the provider is called, so each attempt is preceded by its `llm_route`
   payload.
2. If the attempt fails, it classifies the failure, updates the provider's
   circuit, and asks the router for the next healthy provider in the same tier's
   fixed order. That decision has dimension `fallback`, rule
   `fallback.next_healthy`, the matched call-site rule in `matched_rule_id`, and
   `fallback_from` and `previous_failure` naming the failed attempt.
3. A provider is never tried twice in one call. When every candidate has failed,
   the call raises `LLMCallFailed`, which M4 captures in state so the graph keeps
   running.

| Failure kind | Example | Falls back | Counts toward the circuit |
| --- | --- | --- | --- |
| `timeout` | No output before the first-output limit, or the call limit expired | yes | yes |
| `rate_limit` | HTTP 429 | yes | yes |
| `server_error` | HTTP 5xx, Anthropic overloaded (529) | yes | yes |
| `connection` | Network failure | yes | yes |
| `auth` | HTTP 401 or 403 | yes | yes |
| `not_found` | Unknown model ID (HTTP 404) | yes | yes |
| `configuration` | No credential for the provider | yes | yes |
| `unknown` | Any other exception | yes | yes |
| `bad_request` | HTTP 400 for this request | yes | no |
| `context_overflow` | Prompt too long for the model | yes | no |
| `refusal` | Anthropic `stop_reason: refusal`, an OpenAI refusal, a Gemini safety block | yes | no |
| `invalid_output` | Structured output missing or not matching the schema | yes | no |
| `empty_response` | No text and no tool calls | yes | no |
| `deadline` | The turn deadline cut the attempt short (ADR 0025) | no time left, so no | no |

- **Refusals.** Anthropic returns a refusal as a successful response with
  `stop_reason: "refusal"`. The executor treats it as a failed attempt and falls
  back to another company, as Anthropic's documentation recommends. A refusal is
  about the request, not the provider's health, so it does not open the circuit.
- **Circuit breaker.** After 3 consecutive health failures
  (`LLM_CIRCUIT_FAILURE_THRESHOLD`) a provider's circuit opens and the router
  skips it for 30 seconds (`LLM_CIRCUIT_COOLDOWN_SECONDS`). Then one trial call is
  allowed: success closes the circuit, failure reopens it. If every configured
  provider's circuit is open, the router still tries the first one rather than
  refuse the call. State is per process.
- **Missing credentials.** A provider without an API key is skipped with the note
  "not configured", and its tier falls back. Startup never depends on a provider.
- **Timeouts.** A streamed attempt has a first-output limit of 60 seconds
  (`LLM_FIRST_OUTPUT_TIMEOUT_SECONDS`) and an overall limit of 180 seconds
  (`LLM_CALL_TIMEOUT_SECONDS`). Any streamed content counts as output, including
  thinking blocks and tool-call chunks. A non-streaming attempt (structured
  routing, an agent round) has no separate first-output signal, so it is bounded
  as a whole by `LLM_ATTEMPT_TIMEOUT_SECONDS` (45 seconds); a stalled provider
  then falls back while the turn still has time (ADR 0025). Settings validation
  requires three such attempts to fit into `TURN_DEADLINE_SECONDS` minus
  `FINALIZE_RESERVE_SECONDS`. A caller may pass the turn deadline; each attempt
  then gets at most the remaining time, and no new attempt starts after the
  deadline. These limits bound waiting; they never cap output.
- **Streaming fallback.** If a streamed attempt fails after it has emitted text
  (for example a refusal that arrives at the end), the stream yields a
  `ResetEvent`, and the caller must discard that partial text before the
  fallback's tokens arrive.

### The `llm_route` payload

`RouteDecision.to_trace_payload()` returns the event body. An example for a
grounded research answer, produced by the router with no failures:

```json
{
  "type": "llm_route",
  "call_site": "research_synthesis",
  "attempt": 1,
  "provider": "openai",
  "company": "OpenAI",
  "model": "gpt-6-sol",
  "tier": "reasoning",
  "dimension": "capability",
  "rule_id": "research.grounded",
  "matched_rule_id": "research.grounded",
  "signals": {
    "input_tokens": 3100,
    "context_tokens": 2400,
    "token_estimate": "chars/4"
  },
  "candidates": [
    {"provider": "openai", "company": "OpenAI", "model": "gpt-6-sol", "status": "selected", "note": "first eligible provider in the fixed order"},
    {"provider": "anthropic", "company": "Anthropic", "model": "claude-sonnet-5-5", "status": "standby", "note": "eligible fallback"},
    {"provider": "google", "company": "Google", "model": "gemini-3.8-flash", "status": "standby", "note": "eligible fallback"}
  ],
  "reason": "Research synthesis: Grounded research synthesis over about 2,400 retrieved or web context tokens (long-context threshold 12,000). Rule research.grounded selects the reasoning tier, whose primary is OpenAI gpt-6-sol. A grounded answer that cites retrieved or web sources is the user-facing synthesis, so it uses the reasoning tier (ADR 0022).",
  "fallback_from": null,
  "previous_failure": null
}
```

The payload holds no secrets and no raw provider error text. Failure records keep
only a failure kind, the exception class name, the HTTP status, and fixed text.

## 7. Prices and cost estimation

Prices are USD per million tokens on the standard (non-batch) tier, read from each
provider's official pricing page on 2026-10-25. The quoted rows are recorded in
`planning/evidence/m3-pricing-verification-20261025.json`.

<!-- routing-prices:begin -->
| Model | Input | Cached input | Output | Long-context rates (input / cached / output) | Valid | Source |
| --- | --- | --- | --- | --- | --- | --- |
| `gpt-6-sol` | $2.00 | $0.20 | $10.00 | over 272,000 input tokens: $4.00 / $0.40 / $15.00 | current as of 2026-10-25 | https://developers.openai.com/api/docs/pricing |
| `claude-sonnet-5-5` | $2.00 | $0.10 | $10.00 | - | current as of 2026-10-25 | https://platform.claude.com/docs/en/about-claude/pricing |
| `gemini-3.8-flash` | $0.75 | $0.075 | $3.75 | - | through 2026-12-31 | https://ai.google.dev/gemini-api/docs/pricing |
| `gemini-3.8-flash` | $1.50 | $0.15 | $7.50 | - | from 2027-01-01 | https://ai.google.dev/gemini-api/docs/pricing |
<!-- routing-prices:end -->

- `estimate_cost` (`src/llm/pricing.py`) multiplies the provider-reported usage by
  the rate in force on the call date: uncached input, cache reads, cache writes
  (the Anthropic 5-minute and OpenAI 30-minute write rates, when reported), and
  output.
- Output includes reasoning and thinking tokens for all three providers; each
  provider bills them as output. Usage records keep the reasoning share separately
  (`reasoning_tokens`). M1 saw Gemini report 93 output tokens for a one-word
  answer, which is internal thinking, so estimates never assume that output
  equals visible text.
- Gemini 3.8 Flash's published price doubles on 2027-01-01; the table carries both
  windows. Prices must be re-verified before M9 reports costs.

## 8. Model request rules

- Anthropic never receives `temperature`, `top_p`, or `top_k`
  (`tests/app/test_llm_providers.py` checks the request payload). The other two
  models also run at their defaults, because gpt-6-sol accepts only its default
  temperature.
- Structured output uses `method="json_schema"` on every provider; forced tool
  choice is rejected by Claude Sonnet 5.5.
- OpenAI and Anthropic reason or think at their default effort. Gemini runs at
  `thinking_level="low"` (the documented alias of `reasoning_effort` in
  `langchain-google-genai` 4.4.2). `gemini-3.8-flash` supports low, medium (its
  default), and high; `minimal` is not supported for this model.
  - The level was chosen by a pre-registered live comparison (ADR 0022):
    `planning/evidence/m3-gemini-thinking-20261025T214924Z.json`.
  - At `low`, all 14 known-answer quality checks passed, as they did at the
    default.
  - Median streamed time to first text fell from 3.00 s to 1.72 s, and reasoning
    tokens from 1,925 to 293.
  - The level applies to every Gemini call, including Gemini as the last
    fallback for the other tiers.
- No hidden output cap: OpenAI and Gemini use the model's maximum output, and
  Anthropic, which requires `max_tokens`, gets its published maximum (128,000).
- Each SDK retries a transient error once; the router's fallback handles the
  rest.

## 9. Limits

- Token counts used for routing are estimates (characters / 4).
- Circuit state is per process; each Cloud Run instance keeps its own.
- The complexity patterns are a transparent heuristic over English wording. A
  question that is complex without those words goes to the fast tier, and the
  decision's reason says so.

## 10. Verification (M3)

Current rules (after ADR 0022), commit `ba9dbfa`:

- Offline: `planning/evidence/m3-offline-router-20261025T215135Z.json` records
  the decision matrix (three companies selected with no failure injected), the
  typical turns (every knowledge turn involves at least two companies), the
  degraded-condition decisions, and the table comparison with this document. The
  router tests are `tests/app/test_router_*.py` and `tests/app/test_llm_*.py`.
- Live: `planning/evidence/m3-live-router-20261025T215144Z.json` records ten
  bounded scenarios through `LLMExecutor`, at an estimated cost of $0.0045.
  - Gemini, at `thinking_level="low"`, answered supervisor routing, the first SQL
    attempt, and a greeting.
  - OpenAI answered the grounded research answer, the SQL repair, and the
    integrating final answer.
  - Anthropic answered the summary.
  - The three fallback demonstrations used real failures: a model ID that does
    not exist (`not_found`), a 10 ms client timeout (`timeout`), and an open
    circuit. Each fell back to OpenAI with the `fallback` dimension.
- Gemini thinking: `planning/evidence/m3-gemini-thinking-20261025T214924Z.json`
  (Section 8).

Earlier run (rules before ADR 0022), commit `d54b038`, kept unchanged:
`planning/evidence/m3-offline-router-20261025T115812Z.json` and
`planning/evidence/m3-live-router-20261025T115831Z.json`.

- In that run, Gemini at its default thinking level reported most of its output
  as thinking (251 of 266 tokens on a streamed answer), with a time to first text
  of 6.70 s.
- That result, together with the single-provider simple turns, led to ADR 0022.
