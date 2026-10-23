# ADR 0020: Remove Production Output and Call Budgets

- Status: accepted owner decision with agent-chosen safety consequences.
- Owner prompt: [remove the output limit and tool budget](../prompts/2026-10-01T013953Z-fix-heldout-remove-output-and-tool-budgets.md).
- Decision snapshot: [budget removal decision](../evidence/budget-removal-decision-20261001.json).
- Branch: `fix/a1-heldout-unbounded-budgets`.
- Supersedes: the 2048-token default of [ADR 0018](0018-output-budget-and-labeled-truncation.md),
  the shared tool and model call budgets of [ADR 0015](0015-tavily-shared-call-budget.md),
  and the per-turn limit of one geocode and one forecast.
- Requirements: AGENT-02, AGENT-03, LIVE-01. Addresses audit findings H1 and H2.

## Context

The owner directed removal of the current output limit and tool budget. The audit
showed that a detailed answer reached the output budget. It also showed that a
two-city weather comparison failed with HTTP 502 `weather_call_limit`, and that no
graceful synthesis exists when a call budget runs out. A tool budget cannot be
lifted while a model-call budget remains, because every tool round needs a model
call. The final-answer character limit was derived from the output budget.

## Decision

1. Production sets no output-token limit: the provider receives no
   `max_completion_tokens`, and no final-answer character limit applies.
   `A1_MAX_OUTPUT_TOKENS` is unset by default. An explicit value from 64 to 32768
   remains available to evaluation harnesses. With an explicit value, the derived
   answer limit and the ADR 0018 labeled truncation still apply. Labeled truncation
   also covers a model's own output maximum.
2. Production sets no tool-call or model-call count. `A1_MAX_TOOL_CALLS` and
   `A1_MAX_MODEL_CALLS` are unset by default. Explicit values remain available to
   evaluation harnesses and must still leave one model call for synthesis.
3. The per-turn limit of one geocode and one forecast is removed. Coordinate
   provenance is retained and extended: every successful geocode in the turn
   records its validated candidates with the model round that observed them. A
   forecast is allowed only for coordinates recorded in an earlier model round of
   the same turn.
4. The turn deadline becomes the bound on looping and on per-request cost. Defaults
   rise from 45 to 120 seconds per model call (range 1-300) and from 60 to 180
   seconds per turn (range 1-600), so uncapped answers and longer tool chains can
   finish. A turn that does not finish in time returns HTTP 504 `request_timeout`.
5. Unchanged safety controls: input, body, session, and concurrency bounds;
   tool-argument and tool-result size bounds; schemas and allowlists; weather
   provenance; zero automatic transport retries; and the single quotation
   correction.

## Alternatives

- Very high hidden ceilings would contradict the owner's direction; rejected.
- Removing only the tool budget while keeping four model calls would leave an
  effective three-tool limit; rejected.
- Keeping the 45 and 60 second deadlines would turn long answers and chains into
  timeouts; rejected.

## Consequences

- Per-request model and tool usage, and therefore cost, is bounded only by the turn
  deadline, the concurrency limit, upstream quotas, and the model's own maximum
  output. A model that keeps requesting tools runs until the deadline.
- Cloud Run deployment needs a request timeout of at least the turn deadline.
- Without an output cap, an answer that takes longer than the 120-second model
  timeout fails with HTTP 504 instead of returning a labeled partial answer. At the
  audited rate of about 56 tokens per second, that happens at roughly 6,700 output
  tokens. Labeled truncation applies only when an output maximum stops the answer.
  [ADR 0022](0022-deadline-aware-answers-and-quotation-notice.md) later resolved this
  with streaming and a soft deadline, and compacted earlier-turn tool transcripts.
- Every tool result in a turn, up to 12,000 characters each, is resent on later
  model calls and saved with a successful turn. A very long chain can exceed the
  model context window, which returns HTTP 502 `model_failure`. Long successful
  turns also enlarge in-memory session history and later-turn input tokens.
- Explicit settings in a local `.env` or deployment environment still take
  precedence. The owner's local `.env` currently pins `A1_MAX_OUTPUT_TOKENS`.
- The `../../../CLAUDE.md` requirement to bound total tool-call count is replaced by the
  deadline bound, with the owner's authorization. Evaluation runners keep their own
  explicit caps, which are not production limits.
