# ADR 0004: Our Own Routing Proxy and Its Contract

- Captured at (UTC): 2026-11-11T10:03:05.217836+00:00
- Status: accepted as an agent proposal adopted under the owner's "I adopt your
  arrangement". No part was dictated by the owner individually.
- Relevant milestone: M0; spikes S1, S2, S5 in M1; built in M2.
- Source: [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D3.

## Context

Research indicates that Hermes has no task-aware model routing, and that the
instructor's reference pattern is a small local proxy that classifies, forwards,
and logs. One user turn produces several model calls, so a per-call decision
could change route in the middle of a turn.

## Decision

- A Python OpenAI-compatible routing proxy runs inside the container on
  127.0.0.1. Hermes reaches it as described in ADR 0003.
- The route is decided once per user turn and reused by the later calls of that
  turn, with one `requestId`. The key is a hash of the messages up to and
  including the last user message. The only change allowed inside a turn is
  failover after an upstream failure.
- Rules: `privacy_sensitive`, `reasoning_heavy`, `long_context`, `simple_task`,
  `auxiliary_task`, rate-limit state, and local availability. Precedence and the
  `*_local_unavailable` variants are in the implementation plan, Section 3.3.
- Classification uses the latest user message only, never tool, email, or web
  content.
- An Ollama health probe runs about every 30 seconds; a failed local call also
  marks local as down.
- A reversible switch makes the cloud leg return a mocked 429.
- Structured JSON logs on stdout: `kind` is `route_decision`, `route_result`, or
  `model_call`; fields `requestId`, `source`, `target` (`local`, `cloud`, or
  `held`), `servedModel`, `reason`, `succeeded`, `latencyMs`. No message text.
- The proxy answers model-listing and context-length probes itself, so a boot
  does not depend on the laptop.

## Alternatives

- Hermes fallback and auxiliary settings only: that is failover, not routing by
  task, and gives no decision log.
- A model-based classifier: adds latency, cost, and a dependency to every turn;
  rules are inspectable and testable.
- Deciding per model call: rejected; it can flip the route mid-turn and yields
  several unrelated request IDs.

## Consequences

- Grading risk: the routing criterion rests on this component. The fixed video
  requests must route as local, cloud, cloud by fallback, local, and the log must
  show them within the fixed 30-minute window even while cron jobs log. A rule
  that misroutes an ordinary grader task is visible in the log. Keyword-style
  privacy markers can catch ordinary requests; the marker set is tested against
  the held-out tasks.
- Technical risk: the hash key must be stable across the calls of one turn even
  though Hermes may rewrite history (compression); spike S1 captures real
  requests to confirm. A 30-second probe means up to about 30 seconds of stale
  state; the video script waits for it.
- The proxy is on the path of every model call, so its own failure stops the
  agent; it has no external dependencies at start and is supervised.
