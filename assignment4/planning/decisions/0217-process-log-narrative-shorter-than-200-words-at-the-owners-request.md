# ADR 0217: Process Log Narrative Shorter Than 200 Words at the Owner's Request

- Captured at (UTC): 2026-12-10T15:19:12Z
- Status: proposed. The owner asked for a more concise log with fuller
  sections 4 and 5 (prompt record 2026-12-10T151636Z); the agent reads that
  as giving up the narrative floor and proposes the split below. The owner's
  approval of the final log text accepts or reverses it.
- Milestone: M12 (checks T-LOG-01, T-LOG-05, T-LOG-10, T-LOG-11).
- Source: the owner's instruction above; ADR 0021 item 2 and ADR 0027 items 1
  and 2 (agent decisions on the length split); the handout's rule LOG-02 (the
  whole log 200 to 300 words); the counters of scripts/process_log_checks.py.

## Context

ADR 0021 item 2 keeps both length rules at once: a development narrative of
at least 200 words, as the earlier assignments' template asks, in a file of
at most 300 words, as the Assignment 4 handout asks. With the headings (23
tokens), the tool list and one attribution entry per code directory, that
left about 10 words for the verification narrative and what was learned
together; the draft of commit a81c90e6 had "Tests, CI, drills." and two
four- and three-word sentences. The owner found sections 4 and 5 too short
and asked for a more concise, more natural log.

## Decision

1. Owner stated: the log becomes more concise and more natural, and sections
   4 and 5 get more content.
2. Agent proposal, the length split: the whole file stays within 200 to 300
   words by both counting rules of ADR 0013 (handout LOG-02); the
   development narrative is about 125 words; the verification narrative
   about 50 and what was learned about 25. The narrative floor of ADR 0021
   item 2 and ADR 0027 item 1 no longer applies to this file.
3. Everything else of ADR 0021 and ADR 0027 stays: the five headings in
   order, a chronological narrative with what worked, what did not and one
   quoted prompt, one attribution entry per code directory in the template's
   form, and two or three sentences in the last section.

## Alternatives

- Keep the narrative at 200 words and the file at 300: sections 4 and 5 stay
  at about 10 words, which the owner rejected.
- Shorten the tool list or drop the Claude Fable 5.2 credit on tests/ to win
  a few words: the tool list must name every model of the inventory, and 275
  lines of Fable 5.2 tests remain, so both stay.
- Exceed 300 words: breaks the handout's rule, which is the binding one.

## Consequences

- T-LOG-10 fails literally on the narrative count (124 of 200); T-LOG-01,
  T-LOG-08 and T-LOG-11 pass, the file at 298 whitespace tokens.
- Grading risk: the earlier template asks for a development narrative of 200
  to 300 words; a grader who applies that clause literally to Assignment 4
  could mark the narrative short. The Assignment 4 handout's own rule (200 to
  300 words for the whole log, covering the five items) is met, and the
  verification and learning items now have real content, which the review
  check T-LOG-05 needs.
- Technical risk: none; the counters and the files they judge are unchanged.
