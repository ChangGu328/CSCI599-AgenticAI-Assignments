# ADR 0003: Cloud Model Is OpenAI Through ChatGPT OAuth, With an NVIDIA NIM Fallback

- Captured at (UTC): 2026-11-11T10:03:05.164768+00:00
- Status: accepted. Owner-confirmed: OpenAI through ChatGPT OAuth as the cloud
  model, and proceeding with an NVIDIA NIM fallback. Agent proposals adopted with
  it: the interception mechanism, the token handling, and the health check.
- Relevant milestone: M0; to be verified in M1 (spikes S1, S2, S7, S8 of the
  implementation plan, Section 8); built in M2.
- Source: [OpenAI OAuth chosen](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md),
  [request to explain the impact](../prompts/2026-11-11T100302Z-enable-ci-deadline-oauth-impact.md),
  [confirmation](../prompts/2026-11-11T100303Z-confirm-start-m0.md).
- Decision ID: D2.

## Context

The handout names ChatGPT OAuth as the recommended cloud path and also permits
NVIDIA NIM. The plan draft had recommended NIM alone, because a static key has no
single-use refresh token. The owner chose OpenAI OAuth, asked for its impact to be
explained, and then confirmed OpenAI OAuth with NIM as fallback.

## Decision

1. Primary cloud model: OpenAI through the ChatGPT sign-in, using Hermes provider
   `openai-codex`.
2. Mechanism (assumption, to verify in M1): the environment variable
   `HERMES_CODEX_BASE_URL`, found in `hermes_cli/auth_codex.py` at v0.22.7, points
   Hermes at our routing proxy on loopback. Hermes sends its own authenticated
   request in the Responses wire format. The proxy forwards it unchanged to the
   ChatGPT Codex endpoint, or diverts it to laptop Ollama after removing the
   credential.
3. The proxy never stores or logs the token. Our own code never calls the cloud
   model with the ChatGPT credential on its own behalf.
4. Two separate sign-ins, one on the laptop and one on the cloud instance,
   because refresh tokens are single-use (assumption). They are never copied
   between machines.
5. A refreshed `auth.json` is snapshotted to the bucket immediately and restored
   at boot (ADR 0011).
6. A daily token health check reports the state to the owner and to `/health`.
7. NVIDIA NIM, with a static API key in Secret Manager, is the second cloud model
   and the fallback for 404, 429, and authentication failures of the primary.
8. Exact model IDs for the general role, the reasoning role, and NIM are chosen
   from live listings and verified by bounded calls in M1, then pinned.

## Alternatives

- NVIDIA NIM only: simpler credentials, but not the handout's recommended path;
  kept as fallback instead.
- ChatGPT OAuth only: rejected; a failed refresh during grading would leave no
  cloud model.
- An OpenAI API key: not what the owner has chosen and not the handout's
  recommended route.

## Consequences

- Grading risk: if the sign-in on the instance expires or its refresh fails during
  the 48-hour window or the grading period, cloud answers come from NIM. That must
  be visible and logged, and the README must name both models and both
  authentication methods. If both fail while the laptop is off, the agent cannot
  answer, which graders would see.
- Technical risk, highest in this plan: the interception point, the wire format,
  serving that format from Ollama, and persisting a single-use refresh token
  across restarts are all unverified. If spike S1 fails, the routing design must
  be re-decided before M2.
- Device sign-in may be disabled for the owner's workspace; that is an owner
  prerequisite to test early.
- A restart shortly after a token refresh, before the snapshot, can lose the new
  refresh token. The snapshot is immediate for that reason, and the restart drill
  covers it.
- The owner performs every sign-in. Agents never handle the credential values.

## Amendments

- 2026-11-11T10:34:15Z, M0 review, before any ledger event referenced this record: the milestone line now says "to be verified". The NVIDIA NIM fallback was
  confirmed by context: the owner answered "Confirmed, start M0." to the
  coordinator's question that proposed it; the owner did not name NIM in words.
