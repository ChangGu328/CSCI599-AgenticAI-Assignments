# ADR 0021: Router Rules, Fallback, Timeouts, and Pricing

- Captured at (UTC): 2026-10-25T11:56:35.758574+00:00
- Status: agent decisions within the authorized M3 scope (ADR 0020). The tiers
  and call-site shapes come from owner-accepted ADR 0003 and the M0 plan
  (IMPLEMENTATION_PLAN.md Section 3.4); the thresholds, failure handling, and
  timeouts below are new and may be amended by the owner.
- Partly superseded by [ADR 0022](0022-grounded-answers-on-reasoning-tier-and-gemini-thinking.md):
  the research and finalize rules, `FINALIZE_SHORT_TOKENS`, and the ROUTE-04 risk
  below. The rest stands.
- Relevant milestone: M3; requirements ROUTE-01 to ROUTE-06, ROUTE-09.
- Source: [start M3](../prompts/2026-10-25T112851Z-start-m3-llm-router.md).
- Evidence: `../evidence/m3-pricing-verification-20261025.json`.

## Decisions

1. **Hybrid rule table.** `src/llm/rules.py` holds one ordered rule list per call
   site (supervisor, Data Agent SQL, research synthesis, summary, finalize). The
   first match wins, and each call site ends with a catch-all rule. Tiers and
   fallback orders are exactly ADR 0003's. `docs/sections/llm-routing.md` shows
   the same tables, and T-DOC-04 compares them cell by cell.
2. **Thresholds** (estimated tokens):
   - `LONG_CONTEXT_TOKENS` = 12,000 for research and finalize;
   - `FINALIZE_SHORT_TOKENS` = 4,000;
   - `COMPLEX_PART_COUNT` = 2;
   - escalate SQL after 1 validation error;
   - an 8,192-token answer reserve for the context-window check.

   The plan's research context (k = 5 chunks of about 1,200 characters, plus web
   snippets) is about 3,000 to 4,000 tokens, so ordinary questions stay below
   the long-context threshold. Full web pages or many documents exceed it. M9
   may revisit the values with measured data; any change goes through the
   drift-tested document.
3. **Signals.** Deterministic and local: token counts are characters / 4 (no
   tokenizer download at request time), and complexity is a documented regular
   expression over the query (question parts, comparison wording, multi-step
   wording). Every decision labels its token counts as estimates.
4. **Pure router, separate executor.** `route(call_site, signals, health)` and
   `reroute(...)` read only their arguments. `LLMExecutor` owns the clock, the
   circuit breaker, timeouts, and provider calls. Each attempt gets its own
   `RouteDecision`, delivered to the caller's listener before the call. Beyond
   the planned fields, a decision carries `attempt`, `tier`, `company`,
   `matched_rule_id`, `fallback_from`, and `previous_failure`, so a fallback is
   readable without the code.
5. **Failure handling.**
   - Every failure falls back to the next healthy provider in the tier's fixed
     order, and no provider is retried within one call.
   - Only health failures count toward the circuit: timeouts, rate limits,
     server, connection, credential, missing-model, and unknown errors.
     Refusals, invalid or empty output, and request-specific 400s do not.
   - The circuit opens after 3 consecutive health failures, for a 30-second
     cooldown, then allows a half-open trial.
   - If every configured provider's circuit is open, the first one is tried
     anyway, so a stale circuit cannot cause an outage.
   - Anthropic `stop_reason: "refusal"`, an OpenAI refusal, and a Gemini safety
     finish reason are refusals. Classification uses LangChain's shared
     `ModelError` hierarchy, which all three integrations raise.
   - Failure records keep only the kind, the exception class, the HTTP status,
     and fixed text, never the provider's message.
6. **Timeouts.**
   - Each attempt has 60 seconds to its first output (any streamed content,
     including thinking blocks and tool-call chunks) and 180 seconds overall.
     The settings are `LLM_FIRST_OUTPUT_TIMEOUT_SECONDS` and
     `LLM_CALL_TIMEOUT_SECONDS`.
   - An optional turn deadline caps each attempt at the remaining time, and no
     new attempt starts after the deadline.
   - These values bound waiting, not output. M6 sets the turn deadline and may
     tune them.
7. **Streaming fallback.** A stream that fails after emitting text yields a
   `ResetEvent` before the fallback's route and tokens. M4 and M5 must discard
   the partial text and show the switch.
8. **Request shape.**
   - No sampling parameters on any provider. LangChain leaves Gemini 3
     temperature unset unless one is passed, and a test locks that in.
   - No hidden output cap: Anthropic gets its published maximum of 128,000
     tokens.
   - Provider-default reasoning effort; one SDK retry.
   - Structured output uses `json_schema` with `include_raw=True`, so refusals
     and usage stay visible.
9. **Pricing.**
   - A dated table (verified 2026-10-25) with official source URLs.
   - Gemini's two published windows (to 2026-12-31 and from 2027-01-01).
   - OpenAI's long-context rates above 272K input tokens.
   - Cost is estimated from provider-reported usage, which includes reasoning
     tokens for all three providers.
10. **Evidence tooling.**
    - `python -m src.llm.probe --offline` records the decision matrix and the
      document comparison.
    - `--online` makes bounded live calls, capped at `--max-usd` (default 0.75,
      hard limit 1.00).
    - Live fallback is demonstrated with real failures: a model ID that does not
      exist (a real provider error), a 10 ms client timeout on the primary (a
      real timeout), and a circuit opened before the call.

## Alternatives considered

- **An LLM classifier as the router.** Rejected: it costs a call per decision,
  is non-deterministic, and is harder to explain than a rule table.
- **A real tokenizer for signals.** Rejected for routing: it would add a
  provider-specific dependency or a network download at request time. Billing
  still uses reported usage.
- **Counting refusals toward the circuit.** Rejected: a refusal reflects the
  request, and counting it would wrongly bench a healthy provider.
- **Research synthesis always on the reasoning tier.** It would put a second
  company in nearly every turn, at a higher cost. Not adopted, because ADR 0003
  assigns short lookups to the fast tier. It stays available to the owner (see
  risks).

## Consequences and risks

- **Grading risk (ROUTE-04, "always picks the same provider").** A simple
  single-agent turn (supervisor, research.simple, finalize.single) runs entirely
  on Gemini. Comparative, multi-part, repair, summary, and integration turns use
  OpenAI or Anthropic, and every decision shows its rule and signals. A grader
  who tries only simple lookups could still see one provider.
  - Recommendation: keep the ADR 0003 assignment, and make sure the M8 live suite
    and the README's example queries include comparison and summary questions.
  - Alternative for the owner: route `research.simple` to the reasoning tier.
- The complexity patterns are English-only heuristics, and the decision reason
  states which feature triggered.
- Circuit state is per process (per Cloud Run instance).
- The 60-second and 180-second timeouts are untested against long real answers;
  M6 measures them with the turn deadline.
- M4 must pass every LLM call through `LLMExecutor`, emit each `RouteDecision`
  as an `llm_route` trace event, and capture `LLMCallFailed` in state.
