# ADR 0006: Model Access and the Course Priority Order

- Captured at (UTC): 2026-11-19T07:59:11Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: proposed; awaits the owner (keys, budget). The primary model is not
  chosen here; a measured bake-off in M1 chooses it.
- Milestone: M0 (decision); M1 (bake-off).
- Source: handout Section 3, LLMs; verified facts in
  `planning/evidence/m0-verified-facts-20261119.json`.

## Context

The handout says "Course-canonical priority order applies" and lists five
routes: ChatGPT Edu OAuth, NVIDIA NIM Developer access, the Gemini API with a
key, the Anthropic Claude API, local models via Ollama. It calls the first
route "Preferred when the framework supports the OAuth flow", says to pick what
fits, and calls the paid Anthropic API reasonable "if your budget allows and
the task warrants it".

Facts read from primary sources on 2026-11-19, none tested with a key or a
sign-in:

- OpenAI documents ChatGPT sign-in for its own coding agent and for open-source
  or locally run applications; hosted or paid applications need its approval.
  Whether an Edu seat is accepted for use in other applications is untested.
  LangChain's support is a private class that LangChain labels experimental and
  unofficial. The route accepts a restricted request shape. The handout notes
  that the Edu plan gives no API key.
- NVIDIA NIM is free for development, with an unpublished and variable rate
  limit (about 40 requests per minute by one staff statement) and tool calling
  that is documented for only some models. According to the earlier records as
  read by a review agent, no NVIDIA key was ever configured in this
  repository's work.
- The Gemini free tier publishes no limits; they are shown per project. Its
  paid light models cost a few tens of dollars for the planned evaluation.
- USD 0.10 per million input tokens and USD 0.50 per million output tokens is
  the list price of the cheapest listed Anthropic model and of the cheapest
  listed OpenAI Platform model, per the facts file.

## Decision

Proposed:

1. One provider-neutral model factory. Every call logs provider, model
   identifier, input and output tokens, latency and list-price cost. Model
   identifiers live in configuration and are pinned for the whole evaluation
   window.
2. The five routes in the handout's order, each with an outcome that the README
   and one slide state:
   1. ChatGPT Edu sign-in: not used as the backend of the hosted services, for
      the reasons read above. It is probed locally in M1 only if the owner
      asks.
   2. NVIDIA NIM: measured in the bake-off. The owner obtains the key.
   3. Gemini API: measured in the bake-off as the first paid candidate if the
      owner supplies a billed key (its free tier publishes no limits).
   4. Anthropic API: its cheapest current model is a candidate only if routes 2
      and 3 fail the gate.
   5. Local models: not used for the agent.
3. The bake-off in M1 (spike A-3) runs on the project's tool schemas, on about
   50 cases per candidate, per case and with bounded retries. Gate: at least 95
   percent of cases end with a schema-valid tool call or structured output
   within 2 attempts; the 95th-percentile latency and the sustained requests
   per minute are recorded. Among routes 2 to 4, the first in the order that
   passes the gate and can sustain the evaluation run is primary, and the
   measured reason for every step down the order is recorded. The next passing
   route is the fallback on rate limits, timeouts and invalid tool calls. If
   only one route passes the gate, the application runs without a fallback
   model and reports a provider error as a degraded dependency.
4. Embeddings run in process with a small open model, so retrieval is
   deterministic, needs no key and works in a credential-free test job.
5. A spend cap for paid calls is set by the owner before any paid run
   (suggested: USD 45 for the whole project; the highest estimate in the facts
   file for the paid light models is USD 31.20, and 30 percent headroom on it
   gives USD 40.56). The
   harness refuses to start a run that would exceed the remaining budget.
6. No personal or confidential data is sent to any provider; the data is
   synthetic by design.

## Alternatives

- A paid model from the first day: the fewest unknowns, but it skips the
  handout's order without a measured reason.
- A free route only: risks a stalled evaluation or a stalled recording on a
  rate limit near the due date.
- A local model: too slow for hundreds of evaluation runs on the owner's
  laptop, and it would invite a hybrid-routing reading (ADR 0004).

## Consequences

- Grading risk: a literal grader may ask why the first route was not used or
  why a lower route was. The answer must be a documented fact or a measured
  gate result in the README, not an opinion. A model identifier that a provider
  re-routes during the evaluation window would break the comparability of
  runs, so identifiers are dated and pinned.
- Technical risk: free-tier limits and tool-calling reliability are unknown
  until tested with a key; the bake-off is on the first days for that reason.
  If the owner supplies no billed Gemini key, route 3 cannot be measured; the
  record then states that, and the owner decides whether route 4 is measured.
- Cost: bounded by the cap. The measured tokens per session and the spend go
  into the evaluation report.
