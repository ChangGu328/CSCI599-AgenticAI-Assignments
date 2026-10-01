# ADR 0017: Bounded Explicit Quotation Correction

- Status: accepted implementation within the acceptance repair. Its matching rule is
  amended by [ADR 0019](0019-markdown-insensitive-quotation-matching.md), which ignores
  Markdown backtick and asterisk delimiters. Its HTTP 502 on an unverifiable quote is
  replaced by a labeled answer in [ADR 0022](0022-deadline-aware-answers-and-quotation-notice.md).
- Branch: `fix/a1-weather-answer-context`.
- Owner prompt: [resolve acceptance](../prompts/2026-09-30T075449Z-resolve-weather-acceptance-close-pr.md).
- Decision snapshot: [reproduced failure and response](../evidence/quotation-repair-decision-20260930.json).

## Context

Development search answers repeatedly failed the unchanged word-range criterion.
A dedicated structural diagnostic reproduced an answer with one curly quotation
pair containing three words, no quotation-internal newline, and sufficient source
passages. Another diagnostic passed with a 22-word exact quote on the same code.
This establishes variable model compliance for the observed requests. It does not
recover the full formatting of earlier unretained answers. Prompt guidance alone
did not reliably satisfy the explicit range.

## Decision

After successful current-turn Tavily results, recognize a conservative positive
request such as `Provide one exact quotation of 8 to 18 words`. Bounds come from
the current user query, never evaluation fixtures. Requests must start a sentence or semicolon-delimited clause, with optional Please.
Supported verbs are provide,
give, return, include, and select; optional qualifiers are one/a/an/exact/short/
verbatim, followed by quote/quotation, optional of, and a 1-999 inclusive word range
written with `to` or a hyphen. Double/single-quoted query text and backtick spans, nearby negation, multiple matching
ranges, zero/reversed bounds, and unsupported phrasing are left to model guidance.
This is a conservative grammar, not a general English intent parser.

For a recognized request, require at least one double-quoted passage within the
range that occurs in successful current-turn search content after whitespace
normalization. Matching is case-sensitive and does not repair or invent content.
The guard verifies length and verbatim grounding; it does not prove subject
relevance, citation correctness, or every other claim in the answer.

If the draft fails, request one synthesis correction using existing results.
It consumes the unchanged shared model/time/output budgets. Correction tool calls
are rejected before any transport. If no model budget remains, correction fails,
or correction requests a tool, return HTTP 502 with `answer_constraint_failed`.
No invalid draft or correction instruction enters native conversation history.
Observable model counts and usage include the attempted correction. Provider
transport retries remain zero; this is an application-level synthesis correction.

## Alternatives and consequences

Repeatedly running the acceptance suite would not resolve the reproduced failure.
Loosening grading or inserting a fixed quotation would hide it. A general model
critic would add a call even to compliant requests and introduce another judgment.
The selected guard has a narrow, testable contract and costs one additional call
only when correction is needed. An unavailable matching passage or exhausted
budget can fail the request. Unrecognized wording remains best effort; arbitrary
requests and provider nondeterminism are not guaranteed. Tool selection remains
semantic and production does not import evaluation data.
