# ADR 0027: Process-Log Budget and Attribution Unit

- Captured at (UTC): 2026-11-20T08:13:41Z
- Status: accepted. Agent decision under the delegation of ADR 0021, which
  leaves the reconciliation of the template with the handout's length rule to
  the agent; the owner may change it.
- Milestone: M0 (corrections before the merge); applies to M3 (check T-LOG-12)
  and M12.
- Source: [owner's reply](../prompts/2026-11-20T062031Z-owner-chooses-fix-pr68-findings-then-merge.md); ADR 0021; template record
  `planning/evidence/m0-academic-integrity-template-20261120.json`.

## Context

ADR 0021 keeps the template's development narrative of at least 200 words
inside the handout's limit of 300 words for the whole log, and estimated about
85 words for the four other sections. Counted the way checks T-LOG-01 and
T-LOG-10 count, as whitespace tokens with the headings included, the headings
take 23 tokens, which leaves at most 77 tokens for the four other sections when
the narrative has exactly 200. With one attribution entry per package, as
T-LOG-08 asked, the entries would not fit.

## Decision

1. The narrative floor of 200 words stays, as the template asks.
2. The budget: headings 23 tokens, narrative 200 to 202 tokens, the four other
   sections at most 77 tokens together, less every narrative token above 200.
3. The attribution unit of T-LOG-08 is a top-level code directory of the
   archive that holds a model-written module: one entry per such directory, in
   the template's form (T-LOG-11).
4. New check T-LOG-12 at M3: a skeleton `PROCESS_LOG.md` with a placeholder
   narrative of exactly 200 tokens, the real inventory of AI tools and the code
   directories of M3 passes the counters of T-LOG-01, T-LOG-08, T-LOG-10 and
   T-LOG-11, so the budget is tried on real directories long before M12.

## Alternatives

- Lower the narrative floor: it departs from the template that the owner chose
  (ADR 0021).
- One attribution entry that lists every package path: it exceeds 300 tokens
  under a counter that splits paths.
- One entry per module, as in the template's example: it cannot fit in 77
  tokens.

## Consequences

- Grading risk: the log stays within the handout's 200 to 300 words and keeps
  the template's five sections. An attribution grouped by top-level directory
  is coarser than the template's example, so each entry names what was
  generated and what changed; the margin is about one token, which the dry run
  at M3 measures early.
- Technical risk: a reader may count words differently, for example without the
  headings; the plan counts the headings, the conservative reading.
