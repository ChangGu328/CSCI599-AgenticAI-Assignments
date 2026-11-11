# ADR 0001: Workflow Carried Over From Assignment 2, With Fixes

- Captured at (UTC): 2026-11-11T10:03:05.056522+00:00
- Status: accepted. The instruction to continue the Assignment 2 workflow and to
  guarantee code quality, testing, and traceability is the owner's own (explicit).
  The list of fixes is the coordinator's proposal, adopted under the owner's
  "I adopt your arrangement".
- Relevant milestone: M0; applies to M1-M10.
- Source: [start request](../prompts/2026-11-11T100258Z-start-a3-planning.md),
  [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D15.

## Context

Assignment 2 was completed with a planning package, requirement traceability,
decision and prompt records, an append-only event ledger, immutable evidence, a
branch per milestone, and an independent held-out acceptance. The owner asked for
the same way of working. That process also had recorded pain points.

## Decision

Keep, unchanged in substance:

1. the planning package (`AGENTS.md`, implementation plan, milestones,
   requirements, test plan, submission checklist);
2. requirement IDs for every handout clause and trap, with a traceability test;
3. numbered ADRs and English prompt records with real clock times;
4. the append-only event ledger and immutable evidence;
5. a fresh branch per milestone from `origin/main`; ask before push, PR, and
   merge; merge commits only;
6. independent held-out acceptance on the deployed agent;
7. a final rubric audit, a deterministic ZIP, and a release manifest.

Fixes:

| Assignment 2 pain point | Fix |
| --- | --- |
| Repeated local exact-head runs were slow | CI on the exact PR head (ADR 0014) |
| Event digest maps triggered Gitleaks `generic-api-key` findings | Digests are lists of objects with `path` and `sha256` keys |
| A wholesale `git add` committed drafts | Stage named paths only; evidence drafts stay outside the repository |
| grep missed non-ASCII bytes | ASCII checks in Python (`isascii`) |
| Secret patterns missed some providers | Patterns for `nvapi-`, `tskey-`, Telegram, and Discord tokens |
| The release-linkage rule arrived late | Defined in M0 (`AGENTS.md`) |
| A test asserted a deliverable was still a placeholder | No such test |

## Alternatives

- A lighter process to save time: rejected by the owner's priority (ADR 0015).
- Copying the Assignment 2 scripts unchanged: rejected; several are specific to
  that system, and Assignment 3 must not depend on `assignment2/`.

## Consequences

- Grading risk: low and favorable. Traceability and the held-out suite target the
  two Assignment 1 loss patterns. The process itself earns no points, so its cost
  competes with implementation time (see ADR 0015).
- Technical risk: the ledger and evidence volume grow quickly; the digest format
  and named-path staging must be right from the first commit, because a later
  format change would need a superseding record.
- The root `AGENTS.md` still says Assignment 3 is unknown. Updating it is a root
  change on its own branch and PR, outside this decision's files.
