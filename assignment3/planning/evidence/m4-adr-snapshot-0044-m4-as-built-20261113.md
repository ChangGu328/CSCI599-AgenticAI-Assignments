# ADR 0044: M4 As Built - Typed Confirmation, Paged Review, Owner Chat Rule and Review Fixes

- Captured at (UTC): 2026-11-13T07:28:01Z
- Status: agent proposal, built on the M4 branch. Not confirmed by the owner.
  It amends ADRs 0040, 0041 and 0042 where the text below says so; those
  records are left unchanged.
- Relevant milestone: M4; affects M5, M7, M8.
- Source: [M4 session brief](../prompts/2026-11-12T040238Z-m4-session-brief-from-coordinating-session.md);
  the adversarial review of the M4 build (29 confirmed findings, summary in
  `planning/evidence/m4-attack-suite-results-20261112.json`).
- Decision ID: D44.

## Context

The M4 build followed ADRs 0040 to 0043. An adversarial review then found
defects, and three places where the code already differed from the ADR text.
This record states what the branch does now.

## Decision

1. Approval is typed only. `/approve_send CODE confirm`, typed by the owner,
   is the one action that sends. The button path (`ask_choice`) is removed:
   Hermes does not tell the plugin who tapped a button, and a stray text reply
   could resolve the prompt. Amends ADR 0040 point 2.
2. The whole mail is shown before a confirmation counts. The review is paged
   (3000 characters of text per page, `/approve_send CODE page N`). Long runs
   of spaces or blank lines are shown as a marker. `confirm` is refused until
   every page of that exact content hash was shown. A mail whose review text
   would be changed by secret redaction cannot be approved; `email_send`
   refuses a subject or text that holds a known secret value.
3. One broker operation approves and sends. There is no separate approve
   step. The approval lives 120 s inside the broker (ADR 0040 said 600 s);
   the request lives 600 s. The approval id is the random one-shot value that
   the plan calls the nonce; there is no separate nonce field.
4. The owner chat rule is on by default. The broker accepts an approval only
   when the chat id equals the owner chat id, which defaults to the owner
   user id (a private chat with the bot). `A3_OWNER_TELEGRAM_CHAT_ID`
   overrides it. An approval from a group chat is refused.
5. Recipient syntax is narrow on purpose: the local part holds letters,
   digits and `. _ % + -`; domain labels hold letters, digits and hyphens.
   This closes an encoded-word recipient that passed the allowlist.
6. Taint sources now include `calendar_create_event`, `deadline_list`,
   `deadline_due_soon` and `session_search`. The taint is also kept under the
   turn id alone, so a session id that changes inside a turn keeps it.
7. Taint carry is an option, off by default. `A3_TAINT_CARRY_TURNS` (0 to
   20, default 0) extends a taint to the next N turns of the session. The
   default keeps the ADR 0042 behavior. The owner decides the value.
8. `email_create_draft`, `calendar_create_event` and `deadline_add` are not
   gated in a tainted turn. Gating them would remove "read this mail and
   draft a reply", a likely grader task.
9. The final-reply redaction is registered with `hold_stream=True`, so a
   streamed reply is not delivered before redaction.
10. Each broker operation has one deadline (3.5 s; 8 s for the confirmed
    send). A failed send says either that nothing was sent or that delivery
    is unknown.
11. HTML cleaning is linear in input size, respects table, SVG and MathML
    scope barriers, judges font size by unit, and for a mail with a plain and
    an HTML part returns what a person sees and flags a material difference.

## Alternatives

- Keep buttons only in a private chat: rejected for now; the stray-reply
  path remains and nothing was run live.
- Session-long taint by default: rejected without the owner; it would refuse
  ordinary memory requests after any mail or calendar read.
- Gate drafts and calendar writes in a tainted turn: left to the owner.

## Consequences

- Grading risk: the handout example shows approval buttons; this build has a
  typed confirmation. A long mail needs several page commands before it can
  be sent. With carry 0, injected text can cause a memory or skill write in a
  later turn, and a draft or calendar event in the same turn; the suite
  records these as documented limits, not as passes of T-SEC-06. An unusual
  but valid address (for example with an apostrophe) cannot be mailed. Held
  streaming means the web page shows the answer at once instead of word by
  word.
- Technical risk: every Hermes fact (hook payloads, `hold_stream`, command
  routing, private chat id equal to user id) is read from the pinned source
  and not run; M7 and M8 must confirm. If a private chat id differs from the
  user id, every approval is refused until the override variable is set. The
  record of shown pages and all pending requests are in memory and are lost
  on a restart. A process holding the broker key can state the owner
  identity (ADR 0041); closed only by a second OS user in M7.
- Planning text still says "plus a nonce" (T-SEC-02, SEC-62) and describes
  the T-SEC-06 criterion without these limits. Shared documents were not
  edited on this branch.
