# The Owner Starts the Feature Milestones M4 to M8 (M8 Session Record)

- Captured at (UTC): 2026-11-26T07:34:08Z
- Source: project owner, a message to the coordinating session, relayed to
  this M8 session in that session's task brief.
- Capture mode: faithful English translation from Chinese, as given in the
  coordinating session's brief.
- Capture note: the message reached the coordinating session shortly before
  2026-11-26T07:29:11Z, that session's first clock reading; its exact arrival
  time was not captured. The time above is this session's own clock reading
  when the record was written, not the arrival time. The M4, M5, M6 and M7
  sessions record the same instruction on their own branches.
- Milestone: M8 (Long-term memory with cross-session persistence); the
  instruction covers M4 to M8.
- Authority: explicit owner instruction.
- Working branch: `a4/m8-memory`, created from `origin/main` at `200205ff`.

## Translated request

"M0 to M3 are all marked complete and accepted. Start advancing the feature
milestones M4 to M8: open new sessions and advance each milestone's task
acceptance in its own session."

## Agent interpretation

Explicit in the owner's message:

- M0 to M3 are complete and accepted.
- The feature milestones M4 to M8 start now, each in its own session, and each
  session works toward the acceptance of its own milestone.

Agent reading, not the owner's words:

- This session owns M8 on the branch `a4/m8-memory`. Its exit checks are the
  16 rows of `planning/TEST_PLAN.md` whose Milestone cell is M8, and its
  screen is the memory view (plan Section 11.2).
- The parallel terms of plan Section 11.3 apply: the feature lives in its own
  package (subgraph, tools, one SQL file per schema, one interface partial);
  the grants file is generated from the per-schema files; the M3 shared
  types, the state schema and the trace event schema do not change without
  the owner's word; a check that needs another feature's machinery runs
  against the M3 stub nodes with labelled test doubles (test-plan rule 7) and
  M9 reruns it on the merged build; at most one lock-file change per branch,
  asked of the owner first; decision records of this session use only
  numbers 0101 to 0110; the local database container is
  `csci599-a4-m8-pg` on 127.0.0.1:55438.
- M8 depends on M6 in `planning/milestones.json`, because the memory write
  path accepts only approved resolutions and ledger events. M6 is built at
  the same time in another session. This session starts with every part that
  does not need M6 (memory schema and grants, recall and its tests, the
  memory view, the write path against the M3 approval stub with labelled
  test doubles) and finishes after M6 is merged into main, by merging
  `origin/main` into this branch and running the dependent checks on the
  real approval path. `workflow.py milestone --status complete` refuses
  while M6 is incomplete.
- The plan date for M4 to M8 is 2026-12-01 midday PT, with no slack (plan
  Section 11.4). If M6 merges late, the session says so at once and plans
  the remaining M8 steps against it. The due date never narrows scope.

Not granted by the message: any paid model call, cloud action or redeploy
(each needs a cost report and the owner's go-ahead in this session), any
push, pull request or merge, any change to `planning/milestones.json`, the
lock file, the shared types, the state schema or the trace event schema, and
any root change.
