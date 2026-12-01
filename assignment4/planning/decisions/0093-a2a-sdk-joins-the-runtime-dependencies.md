# ADR 0093: a2a-sdk Joins the Runtime Dependencies

- Captured at (UTC): 2026-11-26T08:54:25Z
- Status: accepted. The owner's decision (prompt record 2026-11-26T08:52:09Z,
  decision 1); the wording of the change is the agent's.
- Milestone: M7 (the one lock-file change of the branch family of M7, plan
  Section 11.3).
- Source: [owner's decision](../prompts/2026-11-26T085209Z-owner-approves-the-six-m7-decisions.md);
  ADR 0005 (a2a-sdk 1.3.1 is the pinned release), ADR 0032 (dependency groups,
  the lock file and its cooling window), ADR 0038 (spike A-1 on this release);
  the license delta `planning/evidence/m7-dependency-licenses-delta-20261126.json`.

## Context

The service images install the runtime dependencies alone (`uv export` of
`[project].dependencies`; `deploy/Dockerfile`). `a2a-sdk` was locked only for
the `spike` group, so neither the desk nor the counterparty image could serve
or call the A2A link that M7 builds (ADR 0091), and no Docker Compose check of
M7 could run. Plan Section 11.3 allows one lock-file change per branch, merged
before the other branches.

## Decision

1. `a2a-sdk[http-server,postgresql]==1.3.1` is added to
   `[project].dependencies`. It stays in the `spike` group too, which the
   spikes import.
2. `uv lock` adds no package, removes none and changes no version; `uv.lock`
   gains only the project's own two dependency lines. Twelve already locked
   packages enter the runtime closure; each was covered by the M1 license
   review, and the delta record restates their licenses.
3. The change goes on its own branch `a4/m7-lock` from `origin/main`; its pull
   request merges first, with a merge commit locked to the exact head after
   the workflow "Assignment 4 offline verification" passes on that head. The
   branch `a4/m7-a2a` then takes it by merging `origin/main`, and so do the
   other branches when they merge main.

## Alternatives

- Install the spike group in the images: it would ship the bake-off's and the
  spikes' packages (openai, jsonschema and others) that the application does
  not use.
- Vendor the A2A protocol by hand on httpx and Starlette: no lock change, but
  the protocol 1.0 implementation would be this project's own, untested
  against the release that spike A-1 measured, and the test kit's run would say
  less.

## Consequences

- Grading risk: none from the change itself. It unblocks the Compose checks
  of M7, without which the gated feature cannot reach its second go.
- Technical risk: low. No version moves; the images grow by the twelve
  packages (SQLAlchemy, asyncpg and the protobuf helpers among them). A branch
  that changes the lock later must merge after this one and keep these lines.
