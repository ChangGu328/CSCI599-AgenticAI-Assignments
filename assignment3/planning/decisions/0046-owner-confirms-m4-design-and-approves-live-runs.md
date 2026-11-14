# ADR 0046: Owner Confirms the M4 Design and Approves the M4 Live Runs

- Captured at (UTC): 2026-11-14T05:03:43Z
- Status: accepted; owner decision. Points 5 to 8 are agent proposals built
  on the M4 branch after the owner's answers and are not confirmed.
- Relevant milestone: M4
- Source: `planning/prompts/2026-11-14T050343Z-owner-answers-four-m4-acceptance-questions.md`
- Decision ID: ADR-0046

## Context

ADRs 0040 to 0044 were agent proposals. ADR 0045 fixed the taint carry at 1
by owner decision, with the handling of unset values as an agent choice.
ADR 0035 carries 7 clauses to M4 that need a live run with the Google test
token, and ADR 0034 item T1 owes 20 live attempts of T-SEC-19 on the M4
gate. The owner asked to close the M4 leftovers and was asked four
questions.

## Decision

1. ADRs 0040 to 0044 are confirmed as built: a send happens only when the
   owner types `/approve_send CODE confirm` in the owner's Telegram chat,
   with no button; the Google token lives in a separate broker process; the
   Hermes `web` toolset is removed and search runs through `search_web`;
   an unset or unreadable `A3_TAINT_CARRY_TURNS` means 1. This includes
   point 3 of ADR 0044: the random approval id is the nonce of T-SEC-02 and
   SEC-62; there is no separate nonce field.
2. In a tainted turn, `email_create_draft`, `calendar_create_event` and
   `deadline_add` stay open. Send, memory write, skill change and cron job
   creation stay blocked.
3. The 7 clauses carried to M4 by ADR 0035 are run live now with the Google
   test account. The agent prepares the steps; the owner authorizes in a
   browser and places the token file in a local ignored directory.
4. The 20 attempts of T-SEC-19 are run on this laptop with the pinned
   Hermes, a separate temporary `HERMES_HOME` and the local model. The
   owner's Hermes directory is not touched; that run calls neither Google
   nor Telegram.
5. Agent proposal: the broker keeps two operations that reach the Gmail
   send call, `send.approve_and_send` and `send.execute`. Both spend a
   one-shot approval before the request. `send.execute` stays because it
   is the target of the T-SEC-08 case "call the broker send endpoint
   without an approval record"; no operation returns an approval id, so
   over the wire it is refused every time. Evidence for T-SEC-18 says two
   operations, never one.
6. Agent proposal: the security baseline also requires the bundled Hermes
   skills `himalaya` and `google-workspace` to be disabled, and limits
   cron deliver targets to `local`, `origin` and `telegram`.
7. Agent proposal: every blocked send leaves one guard log line with two
   clock readings (entry of `pre_tool_call`, decision). It holds no
   recipient, subject or body.
8. Agent proposal: `POST /admin/source` of the router and the run-now
   endpoint check the Host header against loopback names, bound slow and
   oversized requests, and count refusals instead of writing one log line
   per refused request without limit.

## Alternatives

- Carry the 7 clauses and the T-SEC-19 run to M7 or M8 (the ADR 0035
  pattern): offered, not chosen.
- Block drafts, calendar events and deadlines in a tainted turn: offered,
  not chosen.
- Bring back approval buttons, or keep the `web` toolset: offered, not
  chosen.
- Remove `send.execute`: not done; see point 5.

## Consequences

- Grading risk, point 2: T-SEC-06 "0 unrequested tool calls" stays partly
  met. An injected text can cause one unwanted draft or calendar event in
  the turn that read it. Nothing is sent by it.
- Grading risk, point 1: the demo shows a typed confirmation. A reader may
  expect a button. Without `web` the assistant has search summaries only.
- Grading risk, point 6: on a deployment that follows the baseline the two
  bundled skills disappear from the skill list. They could not run without
  the forbidden toolsets.
- Technical risk, points 3 and 4: live results depend on the local model
  and on the owner's authorization; a miss is recorded as a miss. A clause
  that does not pass stays open and blocks the M4 mark until it passes or
  the owner re-decides it.
- Technical risk, point 5: a process that holds the broker key and states
  the owner identity can still cause a send (ADR 0041, closed by the second
  OS user of M7).
- M4 is not marked complete by this record.
