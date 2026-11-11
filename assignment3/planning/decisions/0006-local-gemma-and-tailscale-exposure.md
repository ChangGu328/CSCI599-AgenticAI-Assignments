# ADR 0006: Local Model gemma4:e4b and Tailscale Exposure

- Captured at (UTC): 2026-11-11T10:03:05.326321+00:00
- Status: accepted as an agent proposal adopted under the owner's "I adopt your
  arrangement".
- Relevant milestone: M0; spikes S4 and S5 in M1; used from M2.
- Source: [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D5.

## Context

The laptop has 16 GB of memory and already holds `gemma4:e4b`. Hermes requires a
context of at least 64K for a local model. The instructor's reference run used a
24 GB machine, so this configuration is not validated by the handouts. The video
expects a first local reply in about 45 seconds, the web UI gives up after 120
seconds, and the video is capped at 12 minutes. Any Gemma 4 size is acceptable
without penalty.

## Decision

- Model: `gemma4:e4b` through Ollama with `OLLAMA_CONTEXT_LENGTH=65536`, thinking
  disabled for short local tasks, and a long keep-alive. The README states the
  thinking setting used.
- Numeric gate in M1, measured under recording conditions (recording, browser, and
  Telegram applications open): `ollama ps` shows CONTEXT 65536 and 100 percent
  GPU, and a cold full agent turn through the web UI of the M1 spike stack
  completes in under 45 seconds. The plan adds a warm target and a repeat count
  (Section 8).
- If the gate fails, switch to `gemma4:e2b` before any evidence is collected, and
  record the switch.
- Ollama stays bound to 127.0.0.1. It is exposed only through
  `tailscale serve` on TCP 11434, with a tailnet grant that lets only the agent
  tag reach that port. No Funnel.
- The cloud instance joins the tailnet with a reusable, non-ephemeral, tagged
  auth key kept in Secret Manager, and its tailscaled state is persisted so the
  machine name survives restarts.

## Alternatives

- `gemma4:e2b` from the start: safer for memory and speed; kept as the fallback,
  because e4b gives better answers if it meets the gate.
- A smaller context: not possible; Hermes rejects it.
- Binding Ollama to the tailnet address or all interfaces: rejected; the
  reference reports that it stopped accepting connections after a network change,
  and it widens exposure.
- An ephemeral auth key with in-memory state: rejected; the node could not rejoin
  under the same name after a restart.

## Consequences

- Grading risk: the video is the only evidence of local inference. A slow or
  failed local reply in request 1 or 4 means the video does not prove it. The gate
  exists to find that out in M1, not during recording.
- Technical risk: memory pressure and partial CPU offload on a 16 GB machine; the
  Tailscale path can stop after hours or when the laptop sleeps or a VPN is
  active; the auth key expires after at most 90 days and must outlast regrades
  (credential-expiry ledger).
- Persisting tailscaled state means one more item in the snapshot set
  (ADR 0011).
- The laptop must stay awake, powered, and lid open during the 48-hour window and
  the recording.

## Amendments

- 2026-11-11T10:34:15Z, M0 review, before any ledger event referenced this record: the M1 gate named "the deployed web UI", which does not exist in M1 (deployment
  is M7). The gate is measured through the web UI of the M1 spike stack defined in
  `../TEST_PLAN.md` Section 2 (pinned Hermes, the unmodified instructor web UI,
  tailscaled and a recording proxy), and the same thresholds are measured again
  through the deployed web UI in M8 before the freeze (T-ROUTE-15). The model,
  the thresholds and the fallback are unchanged.
