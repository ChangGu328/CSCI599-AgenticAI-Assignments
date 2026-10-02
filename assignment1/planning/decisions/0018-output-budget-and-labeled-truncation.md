# ADR 0018: Production Output Budget and Labeled Truncation

- Status: accepted implementation choice within the owner-authorized H1 repair. The
  2048-token production default is superseded by [ADR 0020](0020-remove-output-and-call-budgets.md);
  labeled truncation remains in effect. Since [ADR 0023](0023-pre-m5c-runtime-hardening.md),
  the decision 3 notice says the answer reached the output or time limit for the
  request, because production has no configured output limit and the soft turn
  deadline can also shorten an answer (ADR 0022).
- Owner prompt: [cross-audit repair, starting with H1](../prompts/2026-09-30T172930Z-cross-audit-and-output-budget-repair.md).
- Audit evidence: [cross-audit finding H1](../evidence/cross-audit-20260930.json).
- Decision snapshots: [original decision](../evidence/output-budget-decision-20260930.json)
  and [range revision](../evidence/output-budget-decision-revision-20260930.json).
- Branch: `fix/a1-output-budget` from `b7384a658dae1943702ace5b8528e3b8721d0384`.
- Requirements: LIVE-01, AGENT-02, QUALITY-01.

## Context

The cross-audit sent a detailed, reasonable no-tool question to the production
entry point with 512 output tokens per model call. The Responses API stopped at
that budget and returned an incomplete response. The provider adapter rejected
every incomplete response, so the request failed with HTTP 502
`incomplete_model_response` after one model call and unknown usage. The rubric
requires a live URL that answers arbitrary reasonable queries. At roughly 350 to
400 English words, 512 tokens is too small for detailed explanations, and the
all-or-nothing rejection turns a length problem into a service error.

## Decision

1. Raise the production default `A1_MAX_OUTPUT_TOKENS` from 512 to 2048, the top
   of the unchanged accepted range 64-2048. With default call limits, the
   configured output ceiling per request rises from 2,048 to 8,192 tokens.
2. Derive the final-answer character limit from the token budget:
   `max(12000, 8 * A1_MAX_OUTPUT_TOKENS)`, which is 16,384 characters at the new
   default. A fixed 12,000-character limit would reject complete answers that the
   larger budget permits. Tool-result limits are unchanged.
3. When the provider reports an incomplete response whose only reason is
   `max_output_tokens`, and the message contains non-empty text and no valid or
   invalid tool call, the provider marks it as truncated. The agent returns
   HTTP 200 with that text followed by a fixed ASCII notice. The notice says that
   the answer reached the configured output limit and invites a continuation or a
   narrower question. The labeled answer enters native memory like any
   successful turn, so a follow-up such as "continue" has context. Telemetry
   records whether the turn returned a truncated answer.
4. Every other incomplete response still fails with HTTP 502
   `incomplete_model_response`. This covers unknown or other reasons such as
   content filtering, any cut-off or complete tool call, and empty text. A
   truncated tool call is never executed. Response-size and explicit quotation
   checks still apply to labeled answers.
5. System instructions, tool descriptions, routing, and tool budgets are unchanged.

## Alternatives

- Raising the budget without handling truncation still returns 502 for longer
  requests; rejected as incomplete.
- Automatic continuation calls would consume the shared model budget and require
  stitching partial outputs; deferred unless labeled truncation proves insufficient.
- A length instruction in the system prompt would change every answer's style
  without a demonstrated need; not adopted.
- Returning partial text without a label would misrepresent it as complete; rejected.
- Removing the output cap would leave per-request cost unbounded; rejected.
- Widening the range to 64-4096 was the original choice and is superseded. The
  audit's budget-stopped 512-token response took 9.2 seconds end to end, about
  56 tokens per second. At that rate a 4,096-token answer needs roughly 75
  seconds, beyond the 60-second maximum model timeout, so the wider range would
  turn long answers into timeouts instead of labeled answers.

## Consequences

- The configured output-token ceiling per request is four times higher. Cost
  disclosure must use the new ceiling; actual usage remains measured separately.
- Explicit `A1_MAX_OUTPUT_TOKENS` values in a local `.env` or deployment
  environment still take precedence. A deployment must pass its intended value.
- The M4 and M5 evaluators keep their fixed 512-token evaluation budgets.
  Changed runtime hashes require the ADR 0013 cycle: a renewed development run,
  a new freeze, fresh independently authored held-out cases, and one held-out
  execution.
- A targeted, explicitly invoked live verifier checks the audit's long-answer case
  at the new default and forces a small budget to exercise labeled truncation and
  a same-session continuation. It retains metadata only.
