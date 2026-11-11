# Enable CI; Deadline November 17 With One Grace Day; Explain the OAuth Impact

- Captured at (UTC): 2026-11-11T10:03:02.442334+00:00
- Source: project owner, current conversation user request.
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Capture note: captured at the start of M0 for a message received earlier on
  2026-11-11 in the same session. The original receive time was not captured,
  so the time above is the capture time, not the time the owner wrote it.
- Relevant milestone: M0 (decisions D13, D14; clarification of D2).
- Authority: explicit user instruction.
- Working branch: `a3/m0-planning` at `98c4f37` (uncommitted M0 records on top).

## Translated request

"CI: I adopt your suggestion and enable it. The Assignment 3 deadline is
November 17, with one grace day. About the impact of OpenAI OAuth, please explain
it further and more clearly."

## Agent interpretation

- Explicit: CI is enabled for Assignment 3 as the coordinator suggested
  (ADR 0014). The workflow file is a root change with its own branch and PR.
- Explicit: the deadline is November 17 and one grace day is available
  (ADR 0015). The owner did not state a year, a time of day, or a timezone. The
  agent reads the date as 2026-11-17 and assumes 23:59 US Pacific; both are
  agent assumptions.
- Agent inference, not the owner's words: the 48-hour window must start by
  about 2026-11-15.
- Request: a clearer explanation of what choosing OpenAI OAuth implies. The
  coordinator explained it and asked whether to proceed with OpenAI OAuth plus
  an NVIDIA NIM fallback and start M0; the owner answered in the next message.
