# Adopt the Arrangement; Cloud Model Uses OpenAI OAuth; Question About CI

- Captured at (UTC): 2026-11-11T10:03:01.136067+00:00
- Source: project owner, current conversation user request.
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Capture note: captured at the start of M0 for a message received earlier on
  2026-11-11 in the same session. The original receive time was not captured,
  so the time above is the capture time, not the time the owner wrote it.
- Relevant milestone: M0 (decisions D1-D11, D13); affects M1-M10.
- Authority: explicit user instruction.
- Working branch: `a3/m0-planning` at `98c4f37` (uncommitted M0 records on top).

## Translated request

"OK, I adopt your arrangement. The cloud model uses OpenAI OAuth. Also, last time
each local exact-head check took too long; do you recommend using CI?"

## Agent interpretation

- General adoption: "I adopt your arrangement" covers the coordinator's
  recommendations as presented at that point. The records treat D1 and D3 to
  D11 as agent proposals adopted under this sentence, not as decisions the
  owner dictated one by one (ADRs 0002, 0004-0012).
- Explicit: the cloud model uses OpenAI through OAuth. This replaced the
  coordinator's earlier recommendation of NVIDIA NIM as the primary cloud
  model (ADR 0003).
- Question: whether to use CI, because local exact-head checks took too long in
  Assignment 2. The coordinator recommended enabling it; the owner decided in
  the next message (ADR 0014).
- Adoption of a plan is not permission to deploy, spend, publish, push, or
  merge. The restart cadence (D12) was not decided.
