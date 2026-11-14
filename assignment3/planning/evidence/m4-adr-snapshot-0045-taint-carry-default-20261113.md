# ADR 0045: Taint Carry Defaults to One Turn

- Captured at (UTC): 2026-11-13T08:50:21Z
- Status: accepted. The default value 1 is confirmed by the owner. The
  handling of unset and unreadable values is an agent proposal.
- Relevant milestone: M4; affects M5, M6, M8.
- Source: [owner decision](../prompts/2026-11-13T085021Z-owner-sets-taint-carry-default-1.md); ADR 0042; ADR 0044
  point 7, which this record supersedes.
- Decision ID: D45.

## Context

ADR 0042 ended a taint with the turn. The review showed that text planted in
a mail stays in the conversation, so the next user message could trigger a
memory, skill or cron write. ADR 0044 added the option
`A3_TAINT_CARRY_TURNS` with default 0 and left the value to the owner.

## Decision

1. Owner confirmed: the default carry is 1. A turn that read external text
   blocks `email_send`, `memory`, `skill_manage` and `cronjob_manage` in
   that turn and in the next turn of the same session.
2. Agent proposal: an unset, empty or unreadable value means 1. Only a
   written whole number from 0 to 20 is taken as written, so the carry is
   switched off by writing 0 and by nothing else.
3. The refusal texts say that the block can cover the next message and that
   the user can ask again in a later message.

## Alternatives

- Keep 0: rejected by the owner.
- A session-long taint: not chosen; it would refuse ordinary memory requests
  for the rest of a conversation after any read.

## Consequences

- Grading risk: after a mail, calendar, search, deadline or session-search
  read, "remember X" or a send request in the very next message is refused
  once with an explanation; a grader may read that as a memory failure. The
  M5 memory checks and the M6 scheduled jobs must be run with this default.
  Two turns after the read the writes run again, so T-SEC-06 is still only
  partly met offline.
- Technical risk: the carry is counted per session; if Hermes changes the
  session id between two turns the carried taint is lost (the in-turn case is
  covered). Not run against a live Hermes.
