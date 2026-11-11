# ADR 0012: Deployment on a Cloud Run Instance; Degrade in Every Phase

- Captured at (UTC): 2026-11-11T10:03:05.657460+00:00
- Status: accepted as an agent proposal adopted under the owner's "I adopt your
  arrangement". "Degrade instead of fail fast" is also a standing owner priority
  from the Assignment 1 result.
- Relevant milestone: M0; spike S6 in M1; built in M7; drilled in M8.
- Source: [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D11.

## Context

The handout requires a Cloud Run instance, not a service, and suggests 1 vCPU and
1 GiB as the starting size, with 2 GiB allowed when the reason is recorded.
Research indicates that instances are a preview feature with a shared CPU model.
The instructor start script exits when a child process dies, which turns a
dependency failure at boot into a restart loop.

## Decision

- Deploy a Cloud Run INSTANCE with `gcloud beta run instances`. Never use a
  service deploy command.
- Size: 1 vCPU, 1 GiB, unless a measured reason requires 2 GiB; the measurement
  and the reason go in the report.
- Measure the shared-CPU budget in M1 and again in M8, and design for a low idle
  cost.
- Every dependency failure degrades and reports in every phase: boot, request,
  cron job, and shutdown. The fault matrix in the implementation plan, Section 5,
  defines the expected behavior per cell; each cell gets a deployed drill.
- Secrets are read at run time by our code, so a missing secret disables one
  feature and does not prevent the start (assumption A-13).
- `/health` answers 200 with per-dependency status.
- The region is chosen in M1 by a real create. No cloud resource is created
  before the owner's go-ahead for that milestone, with the budget reported first.

## Alternatives

- 2 GiB from the start: allowed, but needs a measured reason; Hermes is reported
  to idle at about 300 MB.
- A Cloud Run service: explicitly not what the handout asks for.
- Keeping the instructor script's exit-on-failure behavior: rejected; it repeats
  the Assignment 1 startup loss.
- Secrets as start-time environment variables: research indicates that an
  unretrievable secret prevents the start, and re-authorization would need a
  restart.

## Consequences

- Grading risk: a grader who reaches a dead or restarting URL sees a failure
  regardless of the cause. Degrading keeps the page and `/health` up. The
  describe output must show an Instance.
- Technical risk: the platform is in preview; restart behavior, the runtime
  limit, and region support are unverified (assumptions A-11, A-12). After the
  burst balance is spent, throttled turns can exceed the web UI timeout. A
  supervisor that never exits must still surface a truly dead process, so it
  restarts helpers with backoff and reports through `/health`.
- Cost: reported before each cloud action; the owner sets the budget alert.
