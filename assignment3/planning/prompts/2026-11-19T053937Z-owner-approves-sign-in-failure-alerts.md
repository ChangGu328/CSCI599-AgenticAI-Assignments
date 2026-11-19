# Owner Decision: Email Alerts for ChatGPT and Google Sign-In Failures

- Captured at (UTC): 2026-11-19T05:39:37Z (clock reading when work on it
  started). The answer arrived shortly before.
- Source: project owner, answer button "Add both alerts" in the session that
  holds the M10 work, to the agent's question "Add the two log-based email
  alerts for ChatGPT and Google sign-in failures?" It followed the owner's
  question (faithful English translation from Chinese): "For the ChatGPT
  sign-in and Google OAuth, which may expire, how did the design handle it at
  the time, and is a new monitor needed?"
- Capture mode: verbatim for the button label; faithful translation for the
  question.
- Relevant milestone: after M10 (grading period). Requirement IDs: REL-04,
  REL-05, REL-23.

## The agent's answer and proposal

- ChatGPT sign-in: Hermes refreshes the access token itself; the rotated
  sign-in is kept in the bucket snapshots and restored at every boot (ADR 0070
  point 6); a cloud 401 goes back to Hermes, which refreshes and retries. A
  refresh token that becomes invalid is not handled, and `/health` shows
  `rejected` only for the health interval right after a 401, so the content
  check rarely sees it.
- Google OAuth: the consent screen is In production (no 7-day expiry); the
  broker refreshes access tokens; a new token in Secret Manager reaches the
  broker within 300 s without a restart. A revoked token is not detected by
  `/health` (`google` checks the stored secrets and a live broker only); the
  watcher sends a Telegram notice after 3 failed reads.
- Proposal accepted: two log-based alert policies that email the existing
  channel `MyEmail`: one on a router `model_call` line to the cloud with
  status code 401, one on a broker call that failed with code `unauthorized`
  or `no_token`.

## Agent interpretation (not the owner's words)

Log-based alerts read Cloud Logging only; nothing in the image, the code or
the instance configuration changes. They are removed with the other alerts
after regrades close.
