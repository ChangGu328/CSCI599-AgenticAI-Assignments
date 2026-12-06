# ADR 0162: The Regenerated Demo World Keeps Rule D2

- Captured at (UTC): 2026-12-06T08:23:00Z
- Status: accepted; the result of the check that ADR 0161 item 4 left open.
- Milestone: M10 (the regenerated demo world); M11 (rule D2 of the sealed set).
- Source: [ADR 0159](0159-the-demo-world-is-regenerated-for-the-memory-recall-beat.md);
  [ADR 0161](0161-the-sealed-set-reproduces-from-the-seal-records-generator-commit.md)
  item 4; the M11 session's report of 2026-12-06, with its owner-approved
  count-only run recorded on a4/m11-sealed-evaluation (prompt record
  2026-12-06T081934Z, commit 0328c3b7).

## Context

ADR 0161 left one check open. Of the demo identifiers that rule D2 names, 9 are
new in the regenerated demo world of 7354b1a3: 5 PO numbers, 2 invoice numbers
and 2 delivery-note numbers. Every other demo identifier was excluded at seal
time, so only these 9 could collide with the sealed set. The M10 session reads
no sealed data. The owner allowed one count-only comparison in the M11
session.

## Decision

1. D2 is rechecked for the 9 identifiers new in 7354b1a3: 0 collisions. The
   M11 session compared them in the identifier registry's comparison form and
   as raw strings against every one of the 10 held-out identifier kinds. It
   printed counts only. Per kind: PO numbers 5 new, 0 equal; invoice numbers
   2 new, 0 equal; delivery-note numbers 2 new, 0 equal; against any held-out
   kind, 0.
2. The regenerated demo world stays on the release candidate. Neither this
   record nor any other names the 9 values.
3. The owner's permission covered this demo world only. If case 3 or the demo
   world changes again, the check needs a new answer from the owner in the M11
   session.

## Alternatives

- Leave D2 unchecked for the 9 values: the sealed set's separation from the
  demo would rest on the draw range alone.

## Consequences

- Grading risk: low. Rule D2 holds for the demo world the video and the demo
  checks use, and the sealed set is unchanged.
- Technical risk: none added; the check read the committed worlds only.
