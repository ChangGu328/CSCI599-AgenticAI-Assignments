# ADR 0019: Markdown-Insensitive Quotation Matching

- Status: accepted implementation choice within the owner-authorized held-out repair.
- Owner prompt: [fix the held-out failure](../prompts/2026-10-01T013953Z-fix-heldout-remove-output-and-tool-budgets.md).
- Diagnosis: [held-out search diagnostic](../evidence/heldout-search-diagnostic-20261001.json).
- Decision snapshot: [quotation decision](../evidence/quotation-markup-decision-20261001.json).
- Branch: `fix/a1-heldout-unbounded-budgets`.
- Amends: [ADR 0017](0017-bounded-quotation-correction.md) matching rule and the
  M4 search grader from [ADR 0013](0013-m4-behavior-evaluation.md).
- Requirements: AGENT-01, LIVE-01, QUALITY-01.

## Context

The first held-out execution against the ADR 0018 freeze failed on its search
case with HTTP 502. A diagnostic replay showed `answer_constraint_failed`. Tavily
returned the official page as Markdown. Its defining sentence wraps the subject
identifier in inline-code backticks. The model quoted that sentence word for word
as the rendered page displays it, without the backticks, in both its draft and its
single correction. The production contract and the M4 grader compare raw
characters after whitespace normalization only, so both treated a faithful quote
as ungrounded. Search snippets from documentation sites routinely contain
Markdown code and emphasis delimiters that readers never see.

## Decision

When checking that a quotation occurs in returned search content, both the
production quotation contract and the M4 search grader remove the Markdown
delimiter characters backtick and asterisk from the quotation and the source,
then normalize whitespace. Word counts use the same comparable form. Words,
letter case, punctuation, and word order must still match exactly; nothing else is
repaired, and the URL, subject-term, and official-domain criteria are unchanged.
The two implementations stay separate so the grader remains an independent check.

## Alternatives

- Instructing the model to copy Markdown delimiters inside quotes would produce
  text that does not appear on the rendered page; rejected.
- Case-insensitive or fuzzy matching would accept quotes that are not verbatim;
  rejected.
- Returning the uncorrected answer instead of HTTP 502 when a recognized contract
  still fails would not repair grounding and is a separate decision (audit finding
  M6); not adopted here.

## Consequences

- A quote that differs from the snippet only by backticks or asterisks now passes
  in production and in grading. Underscores are not removed, because they appear
  inside identifiers.
- The grader is an evaluator input, so the change requires a new runtime freeze
  and fresh independently authored held-out cases. The exposed held-out suite
  becomes the regression suite, and the previous regression suite is archived.
