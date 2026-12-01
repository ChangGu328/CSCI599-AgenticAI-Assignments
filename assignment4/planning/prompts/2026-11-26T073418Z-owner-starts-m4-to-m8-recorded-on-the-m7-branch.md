# The Owner Starts the Feature Milestones M4 to M8 in Parallel Sessions (Recorded on the M7 Branch)

- Captured at (UTC): 2026-11-26T07:34:18Z
- Source: project owner, a typed message in Chinese to the coordinating
  session, relayed to this M7 session in that session's brief.
- Capture mode: faithful English translation from Chinese, as relayed by the
  coordinating session.
- Capture note: the message reached the coordinating session shortly before
  2026-11-26T07:29:11Z, that session's first clock reading. The time above is
  this M7 session's own `date -u` reading when the record was written, not the
  arrival time. The same instruction is recorded on each of the branches of M4
  to M8; the M4 session records the M3 merge outcome, and this record does not.
- Milestone: M7 (Multi-agent collaboration via A2A protocol, the gated fifth
  feature); M4 to M8 as a group.
- Requirements: A2A-01, A2A-02, A2A-03, A2A-05 and the other rows that the M7
  checks of `planning/TEST_PLAN.md` cite.
- Authority: explicit owner instruction.
- Working branch: `a4/m7-a2a`, created from `origin/main` at `200205ff`.

## Translated request

"M0 to M3 are all marked complete and accepted. Start advancing the feature
milestones M4 to M8: open new sessions and advance each milestone's task
acceptance in its own session."

## Agent interpretation

Explicit in the owner's message:

- M0 to M3 are complete and accepted.
- The feature milestones M4 to M8 start now, each in its own session, and each
  session works toward the acceptance of its own milestone.

Agent reading, not the owner's words (the coordinating session's brief and
plan Section 11.3):

- This session owns M7 only, on the branch `a4/m7-a2a`, in its own worktree.
  M4, M5, M6, M7 and M8 run at the same time in separate sessions. M8 depends
  on M6 in `milestones.json`; that dependency is unchanged by this message.
- The parallel terms of plan Section 11.3 apply: the feature lives in its own
  package (subgraph, tools, one SQL file per schema, one interface partial);
  the grants file is generated from the per-schema files; the M3 shared types,
  the state schema and the trace event schema do not change without the
  owner's word, and a request names the other milestones it affects; a check
  that needs another feature's machinery runs against the M3 stub nodes with
  labelled test doubles (test-plan rule 7) and M9 reruns it on the merged
  build; a branch makes at most one lock-file change, it merges before the
  others, and the owner is asked before it is made.
- Decision records of this session use only the numbers 0091 to 0100.
- This session uses its own local PostgreSQL container `csci599-a4-m7-pg` on
  127.0.0.1:55437, never the M3 container on 55433.
- M7 is done when every M7 exit check of `planning/TEST_PLAN.md` passes with
  evidence, the ablation with vendor contact disabled has run, both agents act
  with their own models, the raw A2A frame panel exists, the round-1 attack
  runs of the A2A surfaces ran on a tagged commit before the outbound block
  list, the comparison with the design-gate samples is stored, the second A2A
  go or no-go is recorded before the test-set specification is sealed, and an
  acceptance report settles every check. If A2A cannot pass, the cut is the
  owner's decision (ADR 0004); the agent gives the grading and technical risk
  and a recommendation and applies the fallback only after that decision.
- The plan date for M4 to M8 is 2026-12-01 midday PT, with no slack; the due
  date never narrows scope, and unfinished checks are reported plainly.

Not granted by the message: a paid model call, a cloud action (a deploy update
of the M3 services or of the counterparty service included), a lock-file
change, a change of the shared types or schemas, a push, a pull request or a
merge. Each needs the owner's word in this session.
