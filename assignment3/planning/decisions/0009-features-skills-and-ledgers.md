# ADR 0009: Features, Skills, and the Alert and Activity Ledgers

- Captured at (UTC): 2026-11-11T10:03:05.493121+00:00
- Status: accepted as an agent proposal adopted under the owner's "I adopt your
  arrangement".
- Relevant milestone: M0; built in M3 and M6; checked in M8.
- Source: [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D8.

## Context

The handout lists six advanced features in its Section 2.4 with a minimum of
four, and a floor of four skills. Graders sign in to the test account to plant a
meeting and check the proactive alert, but their only chat surface is the web UI.
The recap is expected to reflect what the agent actually did.

## Decision

- Implement all six advanced features of handout Section 2.4: morning briefing,
  end-of-day recap, email integration, proactive alerts, calendar intelligence,
  and personal knowledge base.
- Skills: calendar, email, web search, weather, and the original custom skill
  (ADR 0008).
- Alert ledger: an append-only record of every alert (event ID, trigger time,
  delivery time, channel, text). The agent can report it in any channel, so a
  grader can ask in the web UI which alerts were sent.
- Activity ledger: a cross-channel record of requests by channel, route counts,
  tools used, drafts awaiting approval, and alerts fired. The recap is built from
  it.
- Alerts are event driven through cron-invoked polling at an interval of at most
  5 minutes, with an immediate alert for an event created inside the lead window
  and a "new event detected" record for any newly created event.
- The briefing always has its three parts: events with schedule gaps, weather,
  and top unread or flagged emails with one-line summaries.
- The README says where briefings and alerts are delivered, the polling interval,
  and how a grader verifies an alert.

## Alternatives

- Four features only (the minimum): less work, but no margin if one is judged
  thin or fails during grading.
- Alerts only in Telegram: rejected; graders could not observe them.
- A recap from Telegram history or a template: rejected; it would miss web UI
  requests and earns partial credit.

## Consequences

- Grading risk: more features means more surfaces a grader can find broken; each
  one needs a deployed check and a place in the fault matrix. The benefit is
  margin above the floor and observable outcomes for the obvious grader tasks.
- Technical risk: polling every 5 minutes or less consumes the shared CPU budget
  (ADR 0012); polling runs avoid a model call when nothing changed. The ledgers
  are new state that must be persisted and must never hold message text beyond a
  short label.
- Whether cron-invoked polling satisfies "event driven" is our reading of the
  handout; it is stated in the README so the grader sees the claim and the
  interval.
