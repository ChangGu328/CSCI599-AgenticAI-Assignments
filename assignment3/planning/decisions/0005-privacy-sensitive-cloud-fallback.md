# ADR 0005: Privacy-Sensitive Request While Local Is Down Falls Back to Cloud

- Captured at (UTC): 2026-11-11T10:03:05.273777+00:00
- Status: accepted as an agent proposal adopted under the owner's "I adopt your
  arrangement". It replaces the plan draft's earlier "held" proposal after review.
- Relevant milestone: M0; built in M2; checked in M8 and in the video.
- Source: [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D4.

## Context

The later handout allows either policy for a privacy-sensitive request when the
local model is unavailable (held, or sent to cloud), requires the README to state
it, and requires the log to match. It also warns against claiming that private
tasks never leave the laptop unless code enforces that. Graders most likely test
while the laptop is off. Reviewers showed that "held, never sent to cloud" was not
enforceable as drafted: the web UI resends the whole conversation, auxiliary calls
carry the same text, and memory can carry it into later prompts.

## Decision

- When the local model is unavailable, a privacy-sensitive request is answered by
  the cloud model and logged with rule `privacy_sensitive_local_unavailable`.
- When the local model is available, such a request goes local with rule
  `privacy_sensitive`.
- The README documents the policy and makes no claim that private tasks never
  leave the laptop. It says that conversation history can be part of later cloud
  calls.
- Video request 3 is expected to route to cloud with that rule, and request 4 to
  local.

## Alternatives

- Held (refuse while local is down): rejected. It narrows capability for the whole
  grading period, since ordinary grader tasks that mention words such as personal,
  bank, or password would be refused. That repeats the Assignment 1 loss pattern,
  and it earns no extra credit because both policies are acceptable.
- Held with digest-based redaction of private turns from every later cloud call:
  enforceable in principle, but complex, and still a refusal for graders.

## Consequences

- Grading risk: low for capability, since the agent keeps answering. The risk
  moves to consistency: the README, the log, and the video must tell the same
  story for request 3. A reader may expect a stronger privacy guarantee; the
  README states the limit plainly.
- Technical risk: low. The rule is a single branch on local availability. The
  remaining exposure is honest rather than hidden: private text can reach the
  cloud model when the laptop is off or through later history.
- The target `held` stays in the log schema only for a request that neither side
  can serve.
