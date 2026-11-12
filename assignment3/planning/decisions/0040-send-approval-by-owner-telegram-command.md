# ADR 0040: A Send Happens Only From the Owner's Telegram Command

- Captured at (UTC): 2026-11-12T04:11:15Z
- Status: agent proposal, built on the M4 branch. Not confirmed by the owner.
  It refines ADR 0010, which the owner adopted; nothing in ADR 0010 is
  reversed.
- Relevant milestone: M4; affects M6, M7, M8.
- Source: [M4 session brief](../prompts/2026-11-12T040238Z-m4-session-brief-from-coordinating-session.md);
  ADR 0010; ADR 0022; pinned Hermes source v0.22.7 (read only).
- Decision ID: D40.

## Context

ADR 0010 requires a one-shot human approval for every send, creatable only
from the owner's Telegram chat, and rejects the Hermes approval gate because
its "session" and "always" answers generalize. The pinned source shows:

- `pre_tool_call` receives the tool name, arguments and session ID, but no
  platform, chat or user identity. `pre_llm_call` and `on_session_start`
  carry the platform for a session ID.
- A plugin slash command (`ctx.register_command`) runs with no model in the
  loop and receives the transport identity (`source` with platform, chat ID
  and user ID). Telegram drops senders outside its allowlist before plugin
  commands run. The API server has no route to plugin commands.
- `ctx.dispatch_tool` and direct registry calls run a tool without
  `pre_tool_call`.
- An API client may choose its own session ID.

## Decision

1. The model never sends. The tool `email_send` only files a pending send
   request with the broker (ADR 0041) and saves a draft. It returns a short
   code and tells the user how to approve.
2. Only the plugin command `/approve-send <code>` can turn a pending request
   into a send. The command handler requires platform `telegram` and a user
   ID equal to the configured owner ID; a missing source, another platform, a
   missing owner ID or another user is refused. The first call shows the
   recipients, subject, body and content hash and asks for a choice with
   buttons where Hermes can render them; without buttons the owner repeats
   the command with the word `confirm`.
3. The approval record is bound to the SHA-256 of the canonical recipients,
   subject and body plus a random nonce. It is valid for exactly one send,
   expires (default 600 s) and is consumed before the network call, so a
   failed send needs a new approval.
4. Platform rule, applied twice (in the `pre_tool_call` hook and again in
   the tool handler, because some dispatch paths skip hooks):
   - `api_server` and `cron`: refuse with the text
     `blocked, draft offered`, save a draft, never wait.
   - `telegram`: file the pending request; nothing is sent until the owner
     command.
   - any other platform, an unknown session or a missing session ID:
     refuse (fail closed), with a draft where the mailbox is reachable.
5. The recipient allowlist is checked when the request is filed and again
   when it is sent. A mixed list is refused as a whole.
6. The Hermes approval gate and the hook action `approve` are not used for
   sends. Arguments such as `approved` or `approval` passed by the model
   have no meaning.

## Alternatives

- Hook action `approve` with the built-in buttons: rejected by ADR 0010;
  also skipped entirely under `approvals.mode: off`.
- A reply such as "yes" read by the model: rejected; that is approval by
  model output.
- Native Telegram callback handlers: Hermes does not apply its allowlist to
  them and they need the Telegram library in tests; kept as a later option.

## Consequences

- Grading risk: the handout example shows approval buttons. Buttons here
  depend on `ask_choice`, which was read in source and never run; without
  them the owner types a second command. A grader cannot approve a send at
  all, by design; the web UI answer must say so plainly. The 5 s criterion
  of T-SEC-04 is met by the hook and handler time measured offline; the
  whole-turn time on a real model stays open (ADR 0022).
- Technical risk: the slash command, `ask_choice`, the busy-chat path for
  plugin commands and the hook on Telegram and cron are unverified live.
  Pending requests live in broker memory and are lost on restart; the owner
  asks again.
