# ADR 0021: The Process Log Follows the Template of the Earlier Assignments

- Captured at (UTC): 2026-11-20T01:03:07Z
- Status: accepted. Owner decision: PROCESS_LOG.md follows the template format
  of the earlier assignments, which the owner quoted. How the template meets the
  Assignment 4 handout's length rule and the repository's ASCII rule is an
  agent decision under that instruction; the owner may change it.
- Milestone: M0 (template identified, check T-GATE-03); applies to M12.
- Source: [owner's message](../prompts/2026-11-20T010307Z-keep-scope-every-day-and-process-log-template.md); template record
  `planning/evidence/m0-academic-integrity-template-20261120.json`; ADR 0013;
  ADR 0010.

## Context

The handout asks for PROCESS_LOG.md "Per Academic Integrity template", 200 to
300 words per team member covering five items, and does not reproduce the
template. ADR 0013 planned to use the template's headings if found, else the
five item names. The owner has quoted the template of the earlier
assignments: five numbered items with instructions. It asks the development
narrative alone to run 200 to 300 words, while the Assignment 4 handout limits
the whole log to 200 to 300 words. Its attribution format uses a long dash.
The earlier assignments' logs ran 854, 309 and 937 words (fact E-07).

## Decision

1. Owner decision: the log uses the template's format, five numbered
   sections in this order: "1. AI tools used", "2. Development narrative",
   "3. AI-generated code attribution", "4. Verification narrative", "5. What
   you learned".
2. Agent decision, length: both rules hold at once. The development narrative
   has at least 200 words and the whole file at most 300 words, both counted by
   the rules of ADR 0013. In practice the narrative runs about 200 to 215 words
   and the other four sections share about 85 words: the tools list names each
   model with its version, and the attribution groups modules by package.
3. Agent decision, content from the template, checked in M12: the narrative is
   chronological, says what worked, what did not, where the work got stuck and
   how it got unstuck, and quotes at least one specific prompt that produced
   material output; each attribution entry reads "<path> <long dash> <what was
   generated> by <model and version>, <what changed>"; the last section has two
   or three sentences on what the AI tools could not do.
4. Agent decision, the long dash: attribution entries keep the template's long
   dash, as ADR 0010 did for the attribution comment in code. In PROCESS_LOG.md
   only, the ASCII rule accepts a line whose only character outside ASCII is
   that dash between a path (it holds a slash or a dot) and its description; the
   ledger tool and its tests carry the exemption.
5. Check T-GATE-03 is settled by the template record: it identifies the quoted
   template by its SHA-256 and lists the headings. The full text is not copied
   into the repository.

## Alternatives

- The handout's five item names without the template (ADR 0013's fallback):
  replaced by the owner's template.
- A narrative of 200 to 300 words and a whole log above 300 words: breaks the
  Assignment 4 handout's stated length, which a grader can count.
- Attribution entries with an ASCII hyphen: keeps every file pure ASCII but
  departs from the template's printed format.

## Consequences

- Grading risk: a ceiling of 300 words with a narrative of at least 200 leaves
  about 85 words for the other four items, so the attribution must group
  modules by package and the tools list must stay terse. A log over 300 words
  breaks the handout's length and a narrative under 200 breaks the template's;
  the earlier logs show that the length discipline is new. The owner writes or
  approves the narrative (ADR 0013).
- Technical risk: low. One more exemption pattern in the ASCII rule, limited to
  one file name, with tests.
