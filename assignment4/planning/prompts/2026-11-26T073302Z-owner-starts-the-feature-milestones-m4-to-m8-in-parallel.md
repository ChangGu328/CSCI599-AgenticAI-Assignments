# The Owner Starts the Feature Milestones M4 to M8 in Parallel (M6 Copy)

- Captured at (UTC): 2026-11-26T07:33:02Z
- Source: project owner, conversation of the coordinating session that
  started this M6 session; a typed message in Chinese, relayed to this
  session in the coordinating session's task brief.
- Capture mode: faithful English translation from Chinese, as relayed.
- Capture note: the message reached the coordinating session shortly before
  2026-11-26T07:29:11Z, that session's first clock reading; its exact arrival
  time was not captured. The time above is this session's own clock reading
  when the record was written. The M4 session records the M3 merge outcome;
  this record does not repeat it.
- Milestone: M6 (Human-in-the-loop approval workflows); the instruction also
  starts M4, M5, M7 and M8 in their own sessions.
- Authority: explicit user instruction.
- Working branch: `a4/m6-approvals`, created from `origin/main` at
  `200205ff` (the merge commit of pull request 78, M3).

## Translated request

The owner's message, in faithful English translation: "M0 to M3 are all
marked complete and accepted. Start advancing the feature milestones M4 to M8:
open new sessions and advance each milestone's task acceptance in its own
session."

## Agent interpretation

Explicit in the owner's message:

- M0 to M3 are complete and accepted.
- The feature milestones M4 to M8 start now, each in its own session, and each
  session works toward the acceptance of its own milestone.

Agent reading, not the owner's words (the parallel terms of plan Section 11.3
and the coordinating session's brief):

- This session runs M6 on the branch `a4/m6-approvals` in its own worktree.
  M4, M5, M6, M7 and M8 run at once; M8 can complete only after M6 is on
  main, so M6 aims to merge early without cutting any check.
- The feature lives in its own package: a subgraph, its tools, one SQL file
  per schema and one interface partial. The grants file is generated from the
  per-schema files.
- The M3 shared types, the state schema and the trace event schema do not
  change. If a change is unavoidable, the session stops and asks the owner,
  naming the other milestones it affects.
- A check that needs another feature's machinery runs against the M3 stub
  nodes with labelled test doubles (test-plan rule 7); M9 reruns it on the
  merged build.
- At most one lock-file change per branch, merged before the others, and only
  after asking the owner.
- Decision records of this session use only the numbers 0081 to 0090.
- The session uses its own local PostgreSQL container
  `csci599-a4-m6-pg` on 127.0.0.1:55436, not the M3 container on 55433.
- Done for M6 means: every M6 exit check of `planning/TEST_PLAN.md` passes
  with evidence and the M6 ablation (auto-approve) has run; the approval inbox
  screen with its four outcomes exists; round 1 of the attack catalog entry
  for the approval surface runs on a tagged commit before the approval guard
  lands where the order allows; the model-written approval modules are
  compared with the samples and tutorials of the design-gate record;
  evaluation tasks exercise the feature from the start, with no demo-only
  path; from the end of M6 a current README with the Capability-to-Code Map,
  a short report, a slide skeleton and a storyboard exist and are kept
  current at every merge; an acceptance report (schema `a4-acceptance/1`)
  and `workflow.py milestone --id M6 --status complete` close the milestone.
- The plan date for M4 to M8 is 2026-12-01 midday PT, with no slack. The due
  date never narrows scope; unfinished checks are reported plainly.

Not granted by the message: a push, a pull request or a merge (each needs the
owner's word), a paid model call, a cloud action (a deploy update of the M3
services included), a lock-file change, or a change of the M3 shared types,
state schema or trace event schema.
