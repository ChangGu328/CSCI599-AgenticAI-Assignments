# Owner Decisions: Four M4 Acceptance Questions

- Captured at (UTC): 2026-11-14T05:03:43Z. The answers arrived while a background build
  was running; no live call was made and nothing that depends on them was
  committed before this file was written.
- Source: the owner, in the M4 session, by choosing one option per question
  in a question dialog. Every chosen option was the one the agent had
  marked as recommended.
- Capture mode: questions and options were written in Chinese; this is a
  faithful English paraphrase. The option labels are translated.
- Relevant milestone: M4. Requirement area: security, acceptance.
- Authority: explicit owner decisions.
- Working branch: `a3/m4-security`.

## Question 1: the 7 clauses that ADR 0035 carries to M4

They need a live run with a Google test token, and the local `.env` holds
no Google token. Options: run them live now (the agent prepares scripts and
steps, the owner authorizes once in a browser with the test account, puts
the token file in a local ignored directory, and authorizes once more for
one clause); or carry them to M7 and M8 by a new ADR.

Owner chose: "Run live now".

## Question 2: the 20 live attempts of T-SEC-19 on the M4 gate

Approve a run on this laptop with the pinned Hermes, a separate temporary
`HERMES_HOME` and the local Ollama model, without touching the owner's
Hermes directory and without calling Google or Telegram? Options: approve;
or do not run and carry to M7.

Owner chose: "Approve the laptop run".

## Question 3: writes that stay open in a tainted turn

In the turn that read mail or a web page, saving a draft, creating a
calendar event and adding a deadline are not blocked (send, memory write,
skill change and cron job creation are). Options: keep them open; or block
them too.

Owner chose: "Keep them open".

## Question 4: the rest of ADRs 0040 to 0044

Confirm as a whole: a send only by the owner typing
`/approve_send CODE confirm` in Telegram (no button); the Google token in
a separate broker process; the Hermes `web` toolset removed (search
through the plugin's own `search_web`); an unset or unreadable
`A3_TAINT_CARRY_TURNS` means 1. Options: confirm as a whole; confirm but
bring back buttons; confirm but keep `web`.

Owner chose: "Confirm as a whole".

## Risks the agent stated with the options

- Q1: about 20 to 30 minutes of owner time and one extra authorization.
- Q2: slow cold starts of the local model; laptop compute only.
- Q3: T-SEC-06 "0 unrequested tool calls" stays partly met; injected text
  may cause one unwanted draft or calendar event.
- Q4: typing is one step more than a button in the demo; without `web`
  there is no page-body fetch, only search summaries.

## Agent interpretation

- Recorded in ADR 0046.
- The laptop run of Q2 covers the pinned Hermes with the M4 plugin and the
  local model only. The live Google run of Q1 uses the test account only
  and creates drafts, never a send, unless the owner approves a send in a
  separate step.
- Neither answer approves a push, a pull request or the completion mark.
