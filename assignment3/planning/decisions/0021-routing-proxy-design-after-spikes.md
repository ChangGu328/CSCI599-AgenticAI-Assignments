# ADR 0021: Routing Proxy Design After the M1 Spikes

- Captured at (UTC): 2026-11-11T13:09:21Z
- Status: accepted as an agent design under ADR 0004 (owner adopted the
  arrangement); built in M2.
- Relevant milestone: M2; affects M4, M7, M8, M9.
- Source: [start M2](../prompts/2026-11-11T130921Z-start-m2.md); evidence
  `planning/evidence/m1-hermes-local-spikes-20261111.json`,
  `planning/evidence/m1-chatgpt-relay-spike-20261111.json`,
  `planning/evidence/m1-cloud-tailscale-spike-20261111.json`.
- Decision ID: D21. Refines D3 (ADR 0004) and D4 (ADR 0005).

## Context

The spikes showed: Hermes with provider openai-codex sends stateless
Responses-format requests to the address in HERMES_CODEX_BASE_URL with its own
bearer token; Ollama accepts the same request on /v1/responses when only the
model name is changed; Gemma needs reasoning effort low for tool calls and is
unreliable with tools; a dead model endpoint makes Hermes hang for about five
minutes; one user turn is several model calls.

## Decision

1. The proxy is a Python package `a3_router` with no runtime dependency outside
   the standard library. It listens on loopback and serves the Responses wire
   format: POST /responses and /v1/responses, GET /models and /v1/models,
   /health, and loopback-only admin endpoints.
2. Cloud route: the request is relayed unchanged, with the caller's own
   Authorization header, to the ChatGPT Codex backend. The proxy never stores
   or logs a credential and never calls the cloud on its own behalf.
3. Local route: the request goes to laptop Ollama /v1/responses through the
   tailscaled SOCKS5 listener; the model name is replaced, reasoning effort is
   set to low, hosted tools are dropped, and Authorization and account headers
   are removed.
4. The route is decided once per user turn and reused by the later calls of that
   turn under one requestId. A different target mid-turn happens only as
   failover.
5. Rules, in order:
   - `auxiliary_task`: an auxiliary call (no tools, short instructions) goes
     local when local is available, otherwise cloud.
   - `privacy_sensitive`: an explicit privacy marker in the latest user message
     or earlier in the conversation goes local; when local is unavailable it
     goes cloud as `privacy_sensitive_local_unavailable` (ADR 0005).
   - `long_context`: an estimated prompt above the local budget goes cloud.
   - `reasoning_heavy`: reasoning cues or a long request go to the cloud
     reasoning model.
   - `tool_task`: requests that need mail, calendar, search or other tools go
     cloud, because local tool calling is unreliable.
   - `cloud_rate_limited`: while a cloud cooldown is active, cloud-bound work
     goes local when local is available.
   - `simple_task`: short simple requests go local; when local is unavailable
     they go cloud as `simple_task_local_unavailable`.
   - `default_cloud`.
6. Failover before any byte reached the caller: local failure falls back to
   cloud; a cloud 429 starts a cooldown and falls back to local; other cloud
   failures fall back to local when it is available. If no route works the
   proxy answers within seconds with a normal assistant message that says so,
   instead of an error that would make Hermes retry for minutes.
7. Local availability comes from a probe of /api/tags about every 30 s and from
   request failures. A reversible switch simulates a cloud 429 (flag file,
   environment variable, or admin endpoint).
8. Logs: one JSON line per event on stdout with kind route_decision, model_call
   or route_result, requestId, source, target, servedModel, reason, succeeded,
   latencyMs and the task properties that drove the decision. No message text,
   no header values.
9. The second cloud model (NVIDIA NIM, ADR 0003) needs a translation between
   the Responses and chat-completions formats and an API key. It is not part of
   this first build; the proxy keeps a slot for it.

## Alternatives

- Chat-completions wire with provider custom: rejected, the ChatGPT sign-in
  path speaks the Responses format.
- Classify every model call independently: rejected, the route could flip
  inside a turn and break tool-call history.

## Consequences

- Grading risk: rule-based classification must be shown to match the tasks; the
  performance report needs evidence for at least three task types. Keyword
  rules can misroute; the log shows the rule so a grader can see why.
- Grading risk: the NIM fallback of ADR 0003 is not built yet; until it is, a
  cloud outage with the laptop off leaves only the fast failure message.
- Technical risk: a privacy marker keeps the whole conversation local while
  local is available, and local answers are weaker.
- The README must state these rules exactly, including that private content
  goes to the cloud when the laptop is off.
