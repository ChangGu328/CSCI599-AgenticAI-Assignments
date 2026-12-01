# The Owner Starts the Feature Milestones M4 to M8 in Parallel Sessions

- Captured at (UTC): 2026-11-26T07:33:12Z
- Source: project owner, conversation of the coordinating session; a typed
  message in Chinese, relayed to this M4 session by the coordinating session
  in its task brief.
- Capture mode: faithful English translation from Chinese, as the
  coordinating session relayed it.
- Capture note: the message reached the coordinating session shortly before
  2026-11-26T07:29:11Z, that session's first clock reading; its exact arrival
  time was not captured. The time above is this M4 session's own clock
  reading when it wrote this record, before any M4 work.
- Milestone: M4 to M8 (start of the feature milestones); this record is kept
  on the M4 branch.
- Authority: explicit user instruction.
- Working branch: `a4/m4-planning`, created from `origin/main` at `200205ff`.

## Translated request

The owner's message, translated: "M0 to M3 are all marked complete and
accepted. Start advancing the feature milestones M4 to M8: open new sessions
and advance each milestone's task acceptance in its own session."

## Agent interpretation

Explicit in the owner's message:

- M0, M1, M2 and M3 are complete and accepted.
- The feature milestones M4, M5, M6, M7 and M8 start now, each in its own
  session, and each session works toward the acceptance of its own milestone.

Agent reading, not the owner's words (the coordinating session's brief and
plan Section 11.3):

- The five sessions run at once. Each feature lives in its own package under
  `src/desk/`: a subgraph, its tools, one SQL file per schema and one
  interface partial; the grants file is generated from the per-schema files.
- No session changes the M3 shared types, the state schema or the trace event
  schema. If a change is unavoidable, the session stops and asks the owner,
  naming the other milestones it affects.
- A check that needs another feature's machinery runs against the M3 stub
  nodes with labelled test doubles (test-plan rule 7); M9 reruns it on the
  merged build.
- At most one lock-file change per branch; it merges before the others, and
  the owner is asked before it is made.
- The decision records of this session use only the numbers 0059 to 0070.
- This session uses its own local PostgreSQL container `csci599-a4-m4-pg` on
  127.0.0.1:55434, not the M3 container on 55433.
- M8 depends on M6 in `milestones.json`; its session can build in parallel,
  but it can be marked complete only after M6 is complete.
- The plan date of M4 to M8 is 2026-12-01 midday PT with no slack; the due
  date never narrows scope, and unfinished checks are reported plainly.
- This session, as the next work unit after M3, also records the merge
  outcome of pull request 78.

Not granted by the message: any paid model call, cloud action or deploy
update, a lock-file change, a change of the shared M3 schemas, or any push,
pull request or merge. Each of these still needs the owner's word in this
session.
