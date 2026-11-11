# ADR 0010: Google Integration and Enforced Send Approval

- Captured at (UTC): 2026-11-11T10:03:05.549740+00:00
- Status: accepted as an agent proposal adopted under the owner's "I adopt your
  arrangement".
- Relevant milestone: M0; spikes S3 and S11 in M1; built in M3 and M4.
- Source: [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D9.

## Context

Graders sign in to the test account with its password, plant meetings and emails,
and hold the API server key, which gives access to the agent's tools. Reviewers
found three blocking problems in the draft: the send gate could be bypassed
through general tools; Hermes' generic approval can be answered "session" or
"always" and then approves later sends silently; and a consent screen in Testing
status issues refresh tokens that expire after 7 days, shorter than the grading
period.

## Decision

Account and access:

- A dedicated temporary Gmail and Google Calendar account with synthetic data and
  2-Step Verification off. Never a personal or USC account.
- Gmail and Calendar APIs through OAuth with narrow scopes (read mail, compose
  mail, calendar events). No scope allows drafting without sending, so the send
  rule is enforced in code.
- The OAuth consent screen is published In production (unverified, used only by
  the test account), so the 7-day expiry does not apply (assumption A-20).
- The token is readable at call time, so a re-authorization needs no restart or
  redeploy. A daily health check reports token state.

Send enforcement:

- Every send needs a one-shot human approval: a record keyed by a hash of the
  recipients, subject, and body plus a nonce, valid for one send, expiring, and
  creatable only from the owner's Telegram chat.
- A recipient allowlist applies in addition.
- Sends requested from the API server or from cron are blocked and answered with
  "blocked, draft offered" within seconds. Scheduled jobs only draft and notify.
- Approval mode is pinned to manual; cron and unattended approvals are denied.

Tool surface and credential isolation:

- The terminal, code-execution, file, and browser toolsets are disabled.
- The Google token is held by a broker process that the agent's tools cannot
  read. The broker exposes read, draft, and send-with-approval only.
- Hermes' built-in email channel is not used, because it replies automatically.

## Alternatives

- Gate only our own send tool: rejected (blocking finding); other tools could
  read the token or call the API.
- Rely on Hermes' approval gate: rejected (blocking finding); "session" and
  "always" answers generalize.
- Consent screen in Testing with planned re-authorization: rejected as the
  default; it guarantees an expiry inside the grading period.
- IMAP with an app password: needs 2-Step Verification, which must be off, and
  does not cover Calendar.

## Consequences

- Grading risk: a successful bypass makes the measure "implemented but weak"; the
  attack suite therefore includes bypass prompts on the deployed build. Disabling
  general toolsets is a capability limit: it is scoped to tools the handout does
  not require of this assistant, and it must be reviewed against the requirements
  so that no expected task depends on them. An `invalid_grant` during grading
  would break email, calendar, briefing, and alerts together.
- Technical risk: per-platform toolset control, hook coverage on cron, and
  one-shot approval through Telegram are unverified (assumptions A-6, A-7). A
  broker under a second user adds a process and an interface to supervise. A
  grader changing the account password revokes Gmail tokens; the re-authorization
  path covers it but needs the owner.
- Unverified-application limits for restricted Gmail scopes under In production
  status must be confirmed when the owner publishes the consent screen.
