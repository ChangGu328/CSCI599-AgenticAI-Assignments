# ADR 0010: Attribution Separator and the ASCII Rule

- Captured at (UTC): 2026-11-19T07:28:17Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: proposed; awaits the owner. Two options are laid out; the agent
  recommends option A.
- Milestone: M0 (decision); applies from the first application file.
- Source: handout Section 7, attribution format; the Assignment 4 instructions,
  which keep every text file ASCII.

## Context

The handout prints the attribution format with a long dash between the source
URL and the rationale. This repository keeps text files strictly ASCII and
checks it on every commit. According to the Assignment 3 records read in this
work unit, the owner decided for that assignment to write the separator as
an ASCII hyphen with no substitution note. That decision has not been repeated
for this one.

A literal grader could compare an attribution line with the printed format
character by character. According to the owner's project notes, Assignment 1
lost marks to literal readings.

## Decision

Proposed, option A (recommended):

1. Write as little adapted external code as possible, so that the question
   rarely arises. The target is zero attribution lines. Every adapted snippet
   also costs words in the process log, which is limited to 300.
2. Where a line is needed, write it exactly as the handout prints it, long dash
   included, and exempt that one line from the ASCII rule: the check accepts a
   non-ASCII byte only on a line that matches the attribution pattern, and a
   test covers the exemption.

Option B: keep the Assignment 3 convention, an ASCII hyphen, with no exemption.

In both options the line names the full source URL and a one-line rationale,
sits at the point of use, and is repeated in `PROCESS_LOG.md`.

## Alternatives

- Avoid the format altogether by never adapting external code. This is the
  target in option A but cannot be promised: a protocol example or a framework
  documentation pattern may have to be adapted, and the handout names
  "framework documentation examples" as sources that need attribution.

## Consequences

- Grading risk: option A matches the printed format exactly; its cost is one
  exemption in the ASCII check. Option B keeps the tree pure ASCII and accepts
  that a literal grader may see a hyphen where the handout prints a long dash.
  Either way the larger risk is an adapted snippet with no line at all. The
  exit lines of M4 to M8 and M12 therefore compare each model-written module
  with the samples and tutorials named in the design-gate record, and a test
  checks that every attribution line in the source also appears in
  `PROCESS_LOG.md`.
- Technical risk: low. The exemption is one pattern and one test.
