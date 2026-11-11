# ADR 0008: Advanced Integration Is an Original Skill in a Public Skill Tap

- Captured at (UTC): 2026-11-11T10:03:05.436908+00:00
- Status: accepted as an agent proposal adopted under the owner's "I adopt your
  arrangement". The act of publishing is not yet authorized: it needs the owner's
  explicit approval at that moment.
- Relevant milestone: M0; spike S9 in M1; built and published in M3, before the
  code freeze.
- Source: [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D7.

## Context

The rubric's advanced-integration criterion can be met for Hermes by an original
custom skill published to a public GitHub repository used as a Hermes skill tap.
Submission needs the location, the commit hash, and a fresh-install transcript; a
direct link to a skill file is penalized. The repository rule says to keep the
coursework private.

## Decision

- Write an original custom skill and publish it to a new public GitHub repository
  used as a Hermes skill tap.
- This is a rubric-mandated exception to "keep the repository private". Its
  boundary: only the skill is public, in a new repository with fresh history. No
  commit, file, or configuration from the coursework repository goes there.
- The skill is self-contained: no private code, no credentials, no dependency on
  our plugin, proxy, or Google access.
- Publication checklist before the owner approves: secret scan of the new
  repository, no USC identifiers or test-account names, a license, the skill runs
  on a clean install.
- Publish and pin before the code freeze. The production image installs the skill
  from the tap at that commit, so the deployed skill equals the submitted hash.
- Submit the location, the commit hash, and a transcript of tap add, install, and
  run on a fresh install of the pinned Hermes version, starting with its version
  line.
- The published commit stays public and unmodified until regrades close.

## Alternatives

- Three or more messaging platforms: more accounts and more live failure points.
- Agent-to-agent integration: depends on another student.
- Publishing after the 48-hour window: rejected; installing the published copy
  would then be a production change that voids the window.

## Consequences

- Grading risk: the criterion is all-or-partial on the form of the evidence. A
  transcript from a non-fresh install, a hash that differs from the deployed
  content, or a direct file link loses credit.
- Technical risk: tap support at the pinned version is unverified (assumption
  A-18). Publishing is irreversible in practice; a mistake in a public repository
  cannot be fully withdrawn.
- Integrity risk: the handout's no-sharing rule covers custom skills in general;
  the exception is justified only by the rubric option and is limited to this one
  skill. The root `AGENTS.md` should record the exception in its own branch and
  PR.
