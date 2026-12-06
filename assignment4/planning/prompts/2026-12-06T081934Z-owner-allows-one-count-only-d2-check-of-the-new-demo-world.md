# The Owner Allows One Count-Only D2 Check of the New Demo World

- Captured at (UTC): 2026-12-06T08:19:34Z
- Source: project owner, an answer to a question the agent asked in the M11
  session, received shortly before this capture.
- Capture mode: faithful English translation from Chinese; the owner picked
  one of the offered options.
- Milestone: M11 (preparation; M9 merged); supports the M10 release-candidate
  tag; rule D2 of the test-set specification (Section 9), seal check C-14.
- Authority: an explicit owner choice; the reading below is the agent's
  interpretation.
- Working branch: `a4/m11-sealed-evaluation`.

## Context

The M10 session regenerated the demo world on `a4/m10-release-candidate`
(commit `7354b1a3`, ADR 0159 on that branch). It asked the M11 session whether
any new demo identifier that rule D2 names equals an identifier of the held-out
set, because the M10 session never reads held-out data. The M11 session's
limits also forbid reading held-out data.

Before asking, the agent checked without reading held-out data:

- The seal run record (`planning/evidence/seal-run-20261205T191712Z.json`)
  names generator commit `9cae1b8d`. Its `excluded_worlds` entry pins the demo
  manifest of that time, `c8100c96...`, which is the demo world before the
  regeneration. Seal check C-14 (D1 to D8 against the development and demo
  worlds) passed.
- `evals.world.exclusion.reference_identifiers` on the old and the new demo
  worlds shows that 9 identifiers are new: 5 purchase-order numbers, 2 invoice
  numbers and 2 delivery-note numbers. Every other identifier is shared with
  the old demo world, so the held-out build already excluded it.

## Question as asked (translated)

The agent asked how to check whether those 9 identifiers occur in the held-out
set. It offered three options:

1. Allow one run (recommended): a count-only script that reads the held-out
   world tables and gold files and prints only, per identifier kind, how many
   of the new demo values match. It prints no held-out value and writes no
   file.
2. The owner runs the script.
3. Skip the check.

## Translated request

The owner's answer to the question above: "Allow one run (Recommended)."

## Agent interpretation

- This is a one-time exception to the M11 session's rule against reading
  held-out data. It covers one run of the count-only script for the demo world
  of `7354b1a3`, and nothing else. A later demo change needs a new owner
  answer.
- The run prints only identifier kinds, the number of new demo values and the
  number of matches. It does not say which demo value matched, because that
  would disclose a held-out identifier. No held-out value goes into the
  repository, a message or a record.
- The agent sends the result to the M10 session. M10 records the D2 recheck
  with its ADR 0159 follow-up on its own branch.
- Not granted by this answer: a push, a pull request, a cloud action, a paid
  call, a held-out task run, or any other read of held-out data.
