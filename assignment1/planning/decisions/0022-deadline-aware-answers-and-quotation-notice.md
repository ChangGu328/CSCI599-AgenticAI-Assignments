# ADR 0022: Deadline-Aware Answers, Transcript Compaction, and Quotation Notices

- Status: accepted implementation choice within the owner-authorized audit repair;
  corrected and amended by [ADR 0023](0023-pre-m5c-runtime-hardening.md). Decision 2
  compaction bounds the live state and model context, not retained memory, which
  ADR 0023 bounds by pruning older checkpoints. After a failed or unusable
  correction, decision 3 now returns the labeled draft, and the truncation notice
  names the output or time limit.
- Owner prompt: [fix medium and low findings](../prompts/2026-10-01T071451Z-fix-medium-and-low-audit-findings.md).
- Decision snapshot: [answer handling decision](../evidence/answer-handling-decision-20261001.json).
- Branch: `fix/a1-audit-medium-low`.
- Addresses audit finding M6 and PR #12 review items 1, 2, 4, 5, and 7. Respects
  ADR 0020: no output-token or call-count limit is reintroduced.

## Context

The PR #12 review found the following:
- An uncapped answer that outlasts the 120-second model timeout returned HTTP 504
  instead of labeled partial text (item 1).
- Every tool result was resent on later rounds and kept in session memory
  indefinitely (item 2).
- The explicit output-budget range exceeded what a model timeout could deliver
  (item 4).
- Truncation detection required an exact `incomplete_details` dictionary (item 5).
- The production quotation contract and the M4 grader disagreed on quotes that
  span a line break (item 7).

Audit finding M6 found that a quotation request still returned HTTP 502 when one
correction could not produce a verifiable quote.

## Decision

1. **Streaming with a soft deadline.** The provider streams model responses. The
   model timeout now limits inactivity between streamed chunks rather than total
   generation time. The agent sets a soft answer deadline: the turn deadline minus
   the smaller of five seconds and ten percent of the deadline. If text-only output
   is still streaming when that soft deadline arrives, the provider stops and returns
   the text so far. That partial answer gets the ADR 0018 truncation notice, with
   the stop reason `turn_deadline`. A partial or complete tool call at the soft
   deadline is never executed; the turn returns HTTP 504 `request_timeout`. With
   streaming, an explicit output budget is limited by the deadline rather than the
   model timeout, which resolves item 4 without narrowing the range.
2. **Transcript compaction.** When a turn succeeds, tool-call messages and tool
   results from earlier turns are removed from the native checkpoint with LangGraph
   `RemoveMessage`. The current turn's transcript is kept, so the next turn can
   still refer to it. Human messages and final answers are always kept. This bounds
   memory growth across turns without limiting tool use within a turn.
3. **Quotation notice instead of 502.** The single quotation correction remains. If
   the draft and its correction both fail the explicit quotation check, the service
   returns HTTP 200. The answer carries a fixed notice that the quoted passage could
   not be verified verbatim against the retrieved sources. If the correction asks
   for a tool, the validated draft is used instead. If the answer was already
   truncated, or an explicit model-call budget is exhausted, no correction is
   attempted. Telemetry records `quotation_unverified`. The
   `answer_constraint_failed` 502 is retired.
4. **Robust truncation detection.** Only the `reason` field of `incomplete_details`
   is compared.
5. **Matching quote extraction.** The M4 grader extracts quotes that span line
   breaks, exactly as the production contract already does.

## Alternatives

- Reintroducing an output cap or call budget contradicts ADR 0020; rejected.
- Dropping all tool transcripts after every turn would break follow-ups about the
  previous turn's tool results; rejected.
- Retrying corrections until a quote verifies has no stopping rule; rejected.

## Consequences

- A truncated stream has no provider usage report, so its token usage is recorded
  as unknown rather than zero.
- Answers to follow-ups about tool results from two or more turns earlier rely on
  the final answers or new tool calls.
- An answer with an unverified quotation is clearly labeled; the M4 grader still
  fails such an answer.
- Runtime and evaluator changes require the ADR 0013 cycle.
