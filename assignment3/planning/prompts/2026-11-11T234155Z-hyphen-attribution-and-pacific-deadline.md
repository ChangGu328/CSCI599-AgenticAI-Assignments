# Decisions: ASCII Hyphen in Attribution Lines; Deadline Is Pacific Time

- Captured at (UTC): 2026-11-11T23:41:55Z
- Source: project owner, current conversation user message.
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Relevant milestone: M0 owner gates (ADR 0016, ADR 0015); affects M10.
- Authority: explicit user decision.
- Working branch: `a3/m0-m3-ledger-cleanup`.

## Translated message

"Use the ASCII hyphen for all of them, and no substitution statement is needed
either. The deadline is PT."

## What the owner was answering

The agent had listed the two open M0 owner gates: (1) ADR 0016, em dash with an
ASCII exemption or ASCII hyphen with a stated substitution, with the agent
recommending the hyphen and a one-sentence substitution statement in the README;
(2) the year, time of day and timezone of the deadline, recorded so far as the
assumption 2026-11-17 23:59 US Pacific.

## Agent interpretation

- Explicit: every attribution format uses the ASCII hyphen. No statement that
  the hyphen replaces the handout's em dash is written anywhere. This differs
  from both options of ADR 0016 and from the agent's recommendation; it is the
  owner's choice. Recorded in ADR 0025.
- Explicit: the deadline is in Pacific Time. The owner did not restate the
  date, the year or the time of day; the agent reads the message as confirming
  the recorded assumption (2026-11-17 23:59 Pacific, which is
  2026-11-18T07:59Z) and records the time of day as still not stated in the
  owner's own words. Recorded in ADR 0026.
