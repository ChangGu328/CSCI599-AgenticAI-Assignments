# Coordinator Notice: Firestore Database Ready; Held-Out Suites Authored and Sealed

- Captured at (UTC): 2026-10-27T22:27:34.496203+00:00
- Source: the coordinating Claude Code session, message sent at about
  2026-10-27T21:5xZ (minute as reported), executing the owner's 21:37:53Z decisions
  (2) and (3) (`2026-10-27T222711Z-m6-page-split-sealed-heldout-and-p1-p12.md`).
- Capture mode: the coordinator's English text, paraphrased. No owner words.
- Relevant milestones: M6 (T-STATE-01, T-LIVE-03), M8.
- Authority: facts reported by the coordinator; the instruction to commit the hash
  commitments before the freeze is the coordinator's.

## Firestore

- A Firestore database `(default)` exists in the shared project, location
  us-west2, Native mode, empty. Assignment 1 does not use Firestore.
- The full record (commands, results, the D8 spike) is committed by the a2-m7
  session, not by this session. This session may cite these facts.
- A bounded live T-STATE-01 check in M6 needs a proposal (what runs, local ADC
  credentials, document paths, cost, cleanup) that the coordinator takes to the
  owner. Until approved, this session uses the emulator.

## Held-out suites (sealed)

- Both suites were authored and sealed by the coordinator. This session receives
  only the hash commitments now, and suite A with its isolation record after its
  freeze record is committed. It must not read the `sealed-heldout-20261027`
  subfolder.
- Authoring method as reported: each suite was written by a fresh Plan-type
  subagent (a type that does not get the repository's AGENTS.md injected), allowed
  exactly two reads (the handout text, extracted from the PDF, and
  `git show d528e58:assignment2/README.md`); each transcript shows exactly those two
  reads plus the hand-back; the suites use the coordinator's schema.
- The coordinator has seen the suite text; the sealing is against the implementing
  sessions.

## Effect

- `planning/evidence/m6-heldout-hash-commitments-20261027.json` records the four
  SHA-256 values before this session's freeze, so any later change to a suite or an
  isolation record is detectable.
