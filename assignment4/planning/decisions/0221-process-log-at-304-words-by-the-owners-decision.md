# ADR 0221: Process Log at 304 Words by the Owner's Decision

- Captured at (UTC): 2026-12-10T16:30:04Z
- Status: accepted. Owner decision: the owner wrote a new section 5 and,
  told that the file then has 304 words against the handout's 300, chose
  "Keep 304 words" over removing a six-word clause.
- Milestone: M12 (checks T-LOG-01, T-LOG-06, T-LOG-10).
- Source: [instruction](../prompts/2026-12-10T162833Z-owner-supplies-a-new-learning-section-for-the-process-log.md),
  [choice](../prompts/2026-12-10T162950Z-owner-keeps-the-304-word-log-and-asks-for-the-p0-p3-plan.md);
  ADR 0217 and ADR 0218 (the length split).

## Context

The owner replaced section 5 of the approved PROCESS_LOG.md (298 words) with
two sentences of the owner's own on keeping control of decisions. The file
became 304 whitespace tokens. The agent offered to remove ", each on its own
pull request" from the narrative (298 words) and stated the risk of keeping
304.

## Decision

1. Owner decision: PROCESS_LOG.md is the owner's file as attached, 304
   whitespace tokens, SHA-256
   c0a3c9563c14e7caddf017d08b514eab72893a4af405d1f930e2b69ea9530ced.
2. The owner's choice is the approval of this file (T-LOG-06).

## Alternatives

- Remove the six-word clause from the narrative (298 words): offered as the
  recommendation, not chosen.

## Consequences

- T-LOG-01 and T-LOG-10 fail on the whole-file count (304 of at most 300);
  T-LOG-08 and T-LOG-11 pass.
- Grading risk: the handout gives the process log 200 to 300 words; a grader
  who counts by whitespace finds 304. The handout's stated penalty is for a
  missing log; the cost of a log 4 words over is not stated.
- Technical risk: none.
