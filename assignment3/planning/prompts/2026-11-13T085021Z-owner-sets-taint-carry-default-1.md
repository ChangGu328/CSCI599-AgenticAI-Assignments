# Owner Decision: Taint Carry Default Is 1

- Captured at (UTC): 2026-11-13T08:50:21Z. The owner's message arrived a few minutes
  earlier in the M4 session; the code change was made before this file was
  written, and nothing was committed before it.
- Source: the owner, in the M4 session, by choosing the reply button the M4
  agent offered after its report.
- Capture mode: the owner's reply quoted as given (English button text); the
  question it answers is paraphrased from the agent's report.
- Relevant milestone: M4 (T-SEC-06). Requirement area: injection defense.
- Authority: explicit owner decision.
- Working branch: `a3/m4-security`.

## Question put to the owner (paraphrase)

Should the taint carry be set to 1 turn instead of the default 0? With 0,
injected text from a mail can cause a memory or skill write one message
later. With 1 that is blocked; the cost is that a request such as "remember
X" in the message right after a mail, calendar, search or deadline read is
refused once. The agent recommended 1.

## Owner reply

"Set carry to 1"

## Agent interpretation

- `A3_TAINT_CARRY_TURNS` defaults to 1. Recorded in ADR 0045.
- An unset or unreadable value means 1, so a typing mistake cannot switch
  the protection off; only a written 0 does. This detail is an agent choice.
- The other open decisions in the report (drafts and calendar writes in a
  tainted turn, typed confirmation without buttons, the removed `web`
  toolset, ADRs 0040 to 0044 as a whole) were not answered and stay open.
