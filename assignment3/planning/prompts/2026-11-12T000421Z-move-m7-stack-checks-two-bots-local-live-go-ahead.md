# Decisions: Move the M7-Stack Checks to M7; Two Bots Exist; Go-Ahead for Local Live Checks

- Captured at (UTC): 2026-11-12T00:04:21Z
- Source: project owner, current conversation user message.
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Relevant milestones: M1, M7.
- Authority: explicit user decision.
- Working branch: `a3/m0-m3-ledger-cleanup`.

## Translated message

"I agree to move the fourth group to M7. There are now two Telegram bots; which
one should I paste into .env? I agree to run the real checks on this machine."

## What the owner was answering

The agent had sorted the open M1 checks into four groups: (1) laptop only;
(2) Telegram; (3) Google; (4) checks that can only run on the M7 deployment
stack, described as: instance CPU, memory and cold start; start with a secret
absent; the second ChatGPT sign-in on the instance and its persistence; a web
UI turn through the SOCKS path; the version pin record. The agent recommended
moving group 4 to the M7 acceptance list with every check and pass criterion
unchanged, and stated the grading risk (results arrive closer to the freeze).
The agent also asked for a go-ahead to run the laptop-only group, which uses
the owner's existing ChatGPT sign-in for a bounded number of calls and no cloud
spend.

## Agent interpretation

- Explicit: the M1 parts of the checks that need the M7 stack move to M7. This
  authorizes the matching change to `planning/milestones.json`. Recorded in
  ADR 0028, which lists the exact check parts; the list follows ADR 0022 and is
  the agent's reading of "the fourth group".
- Stated: two Telegram bots exist. No token or name was given.
- Explicit: go-ahead for the laptop-only live checks of ADR 0022 (label
  LOCAL). Not included: any cloud resource, the Telegram and Google checks, a
  push, a pull request or a merge.
- The question about `.env` is answered in the conversation: the local-test
  bot token goes into the local `.env`; the production bot token is entered by
  the owner into Secret Manager at M7 and never into a file in the repository.
