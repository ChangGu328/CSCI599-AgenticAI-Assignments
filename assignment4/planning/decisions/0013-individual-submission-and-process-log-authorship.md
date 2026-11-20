# ADR 0013: Individual Submission and Process-Log Authorship

- Captured at (UTC): 2026-11-19T07:28:17Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: open; awaits the owner. The plan assumes an individual submission
  until the owner confirms it.
- Milestone: M0; affects scope, the README, the slides and `PROCESS_LOG.md`.
- Source: handout Sections 2, 6 and 7; the semester repository, which describes
  itself as individual coursework.

## Context

The capstone may be done alone or by a team of two. The same rubric applies; a
team is expected to show more scope, and each member submits an own process log.
The owner has not said which applies. The repository holds one student's
individual work for the first three assignments.

The process log is limited to 200 to 300 words and must cover five items: AI
tools used, development narrative, AI-generated code attribution, verification
narrative and what was learned. A missing log costs 10 percentage points. The
handout says the log is "Per Academic Integrity template" and does not
reproduce that template. According to the earlier records as read by a review
agent, a whitespace count of the earlier process logs gives 854, 309 and 937
words for Assignments 1, 2 and 3, under different handout wordings
(`planning/evidence/m0-earlier-assignment-facts-20261119.json`).

## Decision

Assumed until confirmed: an individual submission. The README and the title
slide say "Individual submission" so that the team-scope expectation is not
applied.

Owner action, needed in M0: locate the "Academic Integrity template" the
handout refers to (syllabus, course site, earlier handouts). Its digest is
recorded and the heading test is derived from it. If it cannot be found, that
is recorded and the five item names are used.

Proposed for the process log:

1. The file is `PROCESS_LOG.md` at the root of the submission, named in the
   README.
2. The whole file, headings included, holds between 200 and 300 words by a
   whitespace count, and the body without headings also falls in that range. A
   test enforces both counts, so the file fits either reading of the limit.
3. Its headings are those of the template. If the template cannot be found,
   they are five headings that use the handout's five item names.
4. Agents supply recorded facts: tools and versions actually used, which
   modules were model-written, how each was verified. The owner writes or
   approves the narrative and the "what you learned" item in the owner's own
   words. An agent drafts those two items only if the owner asks for a draft.
5. Adapted external code is kept near zero (ADR 0010), because every
   attribution line must also appear in this file.

## Alternatives

- A long log with full tables, as in earlier assignments: rejected. The handout
  for this assignment gives one limit for the file.
- Leaving the count rule to the upload day: rejected. A log outside the range
  is the cheapest 10 points to lose.

## Consequences

- Grading risk: a log outside 200 to 300 words, or without one of the five
  items, could be treated as missing. Headings that differ from a template the
  graders hold could be read the same way, which is why the template is looked
  for first. A narrative that does not read as the owner's own is an integrity
  risk, which is why authorship is the owner's.
- Technical risk: none.
