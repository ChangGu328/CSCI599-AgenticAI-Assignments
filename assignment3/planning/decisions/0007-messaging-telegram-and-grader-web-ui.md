# ADR 0007: Messaging Is Telegram; the Grader Surface Is the Web UI

- Captured at (UTC): 2026-11-11T10:03:05.383211+00:00
- Status: accepted as an agent proposal adopted under the owner's "I adopt your
  arrangement".
- Relevant milestone: M0; spike S10 in M1; built in M6 and M7.
- Source: [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D6.

## Context

The assistant needs a messaging channel for the owner and a way for graders to
chat with the deployed agent. For Hermes the later handout describes a public web
page that proxies to the Hermes API server, protected by a key submitted
privately.

## Decision

- Messaging: Telegram with long polling (outbound only), a numeric user
  allowlist, and a separate bot for local tests so that only one consumer polls
  each token.
- Briefings, recaps, and alerts are delivered to the owner's Telegram chat. The
  desktop Telegram application is used in the video.
- Grader surface: the instructor `web_ui.py` pattern on the public Cloud Run URL.
  The page listens on the public port and proxies to the API server on loopback.
  `API_SERVER_KEY` (at least 16 characters, per the handout) comes from Secret
  Manager and is submitted only through Brightspace Comments.
- The adapted script carries the attribution comment, and its non-ASCII
  characters are replaced.

## Alternatives

- Discord instead of Telegram: no advantage for this owner.
- Three or more messaging platforms as the advanced integration: rejected in
  favor of the public skill (ADR 0008); more accounts and more failure surface in
  the video.
- Telegram webhooks: would need public inbound handling; long polling needs none.

## Consequences

- Grading risk: graders cannot see the owner's Telegram chat. Anything delivered
  only there (alerts, briefings) would be invisible to them, so the alert ledger
  and the activity ledger make it visible through the web UI (ADR 0009). The web
  UI's 120-second upstream timeout turns a slow turn into a 502.
- Technical risk: a second consumer on the production token causes conflict
  errors; the separate test bot prevents it. The 16-character rule comes from the
  handout and is not confirmed in Hermes documentation (assumption A-9).
- The API server gives access to the agent's tools, so the tool surface and the
  send gate must hold on that platform (ADR 0010).
