# ADR 0211: M12 Early Start: Deliverable Wording and Evidence Copies

- Captured at (UTC): 2026-12-09T10:09:00Z
- Status: proposed. The agent applied each item in its recommended, reversible
  form under the coordinating session's brief (prompt record
  2026-12-09T015752Z); the owner confirms or changes items 1 to 5 in M12.
- Milestone: M12 (checks T-GATE-72, T-VID-08, T-SRC-05, T-SRC-12, T-EVAL-03,
  T-EVAL-12, T-ADV-09 to T-ADV-17, T-GATE-83; GV-01 findings routed to M12).
- Source: the GV-01 triage of M10, ADR 0016 (archive exclusions), ADR 0173
  (text-to-speech narration), ADR 0177 (the open rc-4 defect), ADR 0181 (the
  analysis plan), plan Section 11.5 (the post-freeze delta).

## Context

M12 started early, before the M11 result of record, on the parts that do not
depend on it: the README, the storyboard, the evaluation report, the slides
and the process log. Four wording choices and one evidence question came up.

- The storyboard's beat 1 shows the payment boundary through the grants file
  and a live refusal. The key function of the map's Guardrail 1 row is
  `enforce_daily_caps`, which beat 1 does not show; T-SRC-12 ties that row to
  the removal-test target, so the row cannot simply name another function.
- The memory beat (beat 10) recalls the trusted fact on a case that bills
  single units, so its plan does not need the fact. The M8 drills (T-MEM-01,
  T-MEM-03) do show a session-2 plan citing the recalled fact in its
  `compute_payable` step.
- GV-01 finding F18 asked the README to list AGENTS.md, spikes/ and planning/
  as parts of the submission. ADR 0016 excludes them from the archive, and no
  deliverable may cite planning/ or AGENTS.md.
- The report cited files under planning/evidence/, which the archive excludes
  (finding F8).
- `.env.example` was missing (T-SRC-05). It lies outside the post-freeze delta
  (README.md, PROCESS_LOG.md, docs/ and excluded paths), so it must reach M11's
  freeze commit.

## Decision

1. Beat 1 names no function on screen; beat 7 carries the guardrail function
   caption, `scan_upload`, the key function of the Guardrail 6 row (T-VID-08).
   The Guardrail 1 map row is unchanged.
2. Beat 10 and the README say that the fact is recalled and shown with its
   provenance, not that the video's plan uses it. The report states the M8
   evidence in its own words: the session-2 plan cites the recalled fact in
   its `compute_payable` step, and the payable equals gold in 18 of 18 such
   sessions; no trace prints the factor as an operand.
3. The README follows ADR 0016: its "What is here" table lists only the
   application tree, with no AGENTS.md, spikes/ or planning/. F18's requested
   wording is not applied.
4. Every file the report cites is copied byte-identically from
   planning/evidence/ to `docs/evidence/`, keeping its name and folder, and
   the report cites only the copies (59 files, about 2.9 MB). The archive's
   MANIFEST.json gives their SHA-256. Attack records keep each payload as
   planted, so the synthetic bank numbers of ATK-02 appear in two copied
   records; the report says so.
5. `.env.example` is committed on the M12 branch (02f37c98) with the two key
   names and no values, and the coordinating session is told that it must
   reach M11's freeze.
6. The storyboard's beat table keeps the four-column form and the planned beat
   budgets that `evals/release/demo_driver.py` parses and its tests pin; the
   measured narration lengths of ADR 0173 (548.91 s in all) are a second table.
   The T-GATE-83 row of the test plan names ADR 0173's measured audio lengths
   as a source of narration seconds next to the owner's timed reading, as
   ADR 0173 item 3 already decided.

## Alternatives

- Beat 1 captions `enforce_daily_caps`: rejected, because the beat does not
  show the caps and a caption must name the function engaging on screen.
- Change the Guardrail 1 map row to a function beat 1 shows: rejected, because
  T-SRC-12 ties the row to its removal-test target.
- Re-record beat 10 on a case whose plan needs the fact: more convincing on
  screen, but it changes the demo world after the rehearsal; left to the owner.
- Apply F18 as written: rejected, because it contradicts an accepted ADR and
  would list paths the archive does not hold.
- Cite planning/evidence/ from the report: rejected (ADR 0016).
- A fifth storyboard column: tried in version 3 and reverted, because it hid
  every beat row from the driver and `evals/` and `tests/` do not change after
  the freeze.

## Consequences

- Grading risk: low to medium. A grader may expect the guardrail caption on
  the permission beat (item 1) or a plan that uses memory on screen (item 2);
  the report and the M8 evidence carry the stronger claim. Item 3 risks a
  reader who expects AGENTS.md in the archive; the README lists only what the
  archive holds. Item 4 makes every cited number checkable inside the archive.
- Technical risk: low. The copies are byte-identical and scanned; if M11 or
  M12 cites more files, they are copied the same way. Item 5 needs M11 to carry
  `.env.example` into the freeze, or the release delta check fails.
