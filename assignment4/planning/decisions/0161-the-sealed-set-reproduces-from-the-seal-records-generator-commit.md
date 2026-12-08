# ADR 0161: The Sealed Set Reproduces from the Seal Record's Generator Commit

- Captured at (UTC): 2026-12-06T08:05:21Z
- Status: accepted; agent decision on the M11 session's advice. The rule-D2
  recheck of item 4 waits on the owner's permission in the M11 session.
- Milestone: M10 (the regenerated demo world); M11 (the sealed set).
- Source: [ADR 0159](0159-the-demo-world-is-regenerated-for-the-memory-recall-beat.md)
  (the demo world regeneration at 7354b1a3); the M11 session's answer of
  2026-12-06 to the M10 session's rule-D2 question;
  planning/evidence/seal-run-20261205T191712Z.json (the seal run);
  evals/world/exclusion.py (rule D2).

## Context

A sealed build treats the identifiers of the committed reference worlds (dev
and demo) as taken, reading them from the generator tree
(evals/world/exclusion.py). The seal run of 2026-12-05 used generator commit
9cae1b8d. Its excluded_worlds field pins the dev manifest d214ab4d... and the
demo manifest c8100c96.... Seal check C-14 (rules D1 to D8 against dev and
demo) passed. ADR 0159 regenerated the demo world for the memory-recall beat,
so the current tree's demo manifest is 4369466b.... The exclusion module's
docstring says the reference worlds are "never edited", which is no longer true
for demo.

The M11 session compared the reference identifiers of the old and new demo
worlds without reading sealed data. Every identifier the two share was excluded
at seal time, so it cannot collide. Nine values are new: 5 PO numbers, 2
invoice numbers and 2 delivery-note numbers. None of them is in the dev world.
The other kinds (accounts, agreements, credit memos, documents, items, name
stems, vendor parts) are unchanged.

## Decision

1. The sealed bytes are unchanged; nothing of the sealed set was regenerated.
2. Reproducing the sealed set needs the seal record's generator commit
   9cae1b8d, with dev d214ab4d... and demo c8100c96.... A regeneration from the
   release-candidate tree, whose demo is 4369466b..., would exclude a
   different identifier set and need not reproduce the sealed bytes. The seal
   record names that commit, so its reproduction stands.
3. The docstring of evals/world/exclusion.py is left as it is, because the file
   is a generator source and changing it would move the generator commit that
   later seed files name. This record states the exception: since ADR 0159 the
   demo reference world was regenerated once, and the seal record's commit
   holds the version the sealed build excluded.
4. Rule D2 for the nine new demo identifiers is checked by the M11 session with
   a count-only comparison against the sealed set (matches per kind, no
   value), once the owner allows it there. Its result is recorded in a later
   record. If it finds a match, the demo constraints of case 3 move to the next
   variant and the demo world is regenerated again. Until the result is in,
   the demo world on the release candidate carries this open check.

## Alternatives

- Edit ADR 0159: its pinned digest and its decision would change after the
  fact.
- Change the exclusion docstring: it moves the generator commit for later seed
  files, for a comment.
- Reseal against the new demo: the sealed set would change after its seal,
  which M11's evaluation forbids.

## Consequences

- Grading risk: low. The sealed set keeps its seal and its reproduction path;
  nine identifiers stay to be compared, and a match would be fixed on the demo
  side.
- Technical risk: low. A reproduction attempted from the current tree instead
  of the seal record's commit would differ; this record and the seal record
  both name the commit to use.
