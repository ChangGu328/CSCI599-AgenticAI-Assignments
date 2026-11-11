# ADR 0002: Platform Is Hermes Agent, Pinned to v0.22.7

- Captured at (UTC): 2026-11-11T10:03:05.113067+00:00
- Status: accepted. The owner asked for a comparison and a recommendation, then
  said "I adopt your arrangement". The choice of Hermes is therefore the
  coordinator's recommendation adopted by the owner; the exact pin is an agent
  proposal under that adoption.
- Relevant milestone: M0; to be verified in M1 (spike S1; unverified until then);
  shapes M2-M10.
- Source: [comparison question](../prompts/2026-11-11T100259Z-platform-comparison-question.md),
  [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D1.

## Context

The handout allows OpenClaw or Hermes. Research on 2026-11-11 (documentation and
source reading, not tests) compared them for this owner: a Python developer with a
16 GB laptop, graded through a public URL.

## Decision

- Use Hermes Agent (Nous Research).
- Pin to git tag `v0.22.7`. Research reported that a shallow clone resolved the
  tag to commit `b200f5bc60e31588ba2cb60e288029c4a54ba5fa`; no evidence file
  backs that statement. One review pass reported a different commit for the same
  tag, so M1 must resolve the tag from the upstream repository, record the
  result, and confirm the Python 3.14 base before anything is built on it
  (T-ROUTE-13). A mismatch re-decides the pin in a new ADR. The commit is an
  assumption until then.
- Install from the tag with the lockfile on a Python 3.14 base image pinned by
  digest. Use the same pin on the laptop, in the container, and in the
  fresh-install transcript. Do not use the date tag `v2026.9.24`, which research
  indicates is a different release (0.21.5).
- Print the running version in the startup log.
- The README carries the fork-point attribution (repository, tag, commit,
  license).

## Alternatives

OpenClaw, rejected for these reasons (from research, unverified by us):

- it needed about 2 GiB in the instructor's reference, above the 1 GiB starting
  size;
- plugins and hooks are TypeScript only, so the router and its tests would leave
  the owner's Python tooling;
- its state is SQLite throughout, which conflicts with bucket-backed persistence;
- grader access goes through a Tailscale share link and device pairing rather
  than a public URL with a key.

OpenClaw's advantages were noted: a documented model-override hook and layered
exec approvals.

## Consequences

- Grading risk: Hermes has no built-in task-aware routing, so the routing
  criterion depends entirely on our own proxy (ADR 0004). Hermes refuses a local
  model with less than a 64K context, which stresses the 16 GB laptop (ADR 0006).
  Its built-in email channel replies automatically and must not be used.
- Technical risk: the pin may not match what the instructor tested; a version
  mismatch can change configuration keys and hook behavior. Every Hermes behavior
  this plan relies on is an M1 assumption (plan Section 8).
- A dependency and license record for the pinned tag and each installed skill is
  required before release.

## Amendments

- 2026-11-11T10:34:15Z, M0 review, before any ledger event referenced this record: the status line and the pin bullet now say that the commit and the version-string
  claim come from research and are unverified; nothing in the decision changed.
