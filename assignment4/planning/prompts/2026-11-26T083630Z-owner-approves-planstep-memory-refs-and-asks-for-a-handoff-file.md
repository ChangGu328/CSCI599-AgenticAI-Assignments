# The Owner Approves the PlanStep Memory Field and Asks for a Living Handoff File

- Captured at (UTC): 2026-11-26T08:36:30Z
- Source: two messages of the coordinating session to this M5 session,
  relaying the owner's decision and request; the owner's own words were not
  passed on.
- Capture mode: English summary of the relayed messages, which were written
  in English by the coordinating session; not the owner's words.
- Capture note: the messages arrived shortly before this clock reading; their
  exact arrival time was not captured.
- Milestone: M5 (merge steps and session process); the schema decision itself
  belongs to M8 and is recorded by the M8 session's decision record (range
  0101 to 0110).
- Authority: owner decision and owner request, as relayed.
- Working branch: `a4/m5-retrieval` at `b0c3ba22`.

## Translated request

As relayed by the coordinating session:

1. The owner approved one change to the shared M3 state schema: the M8
   session adds an optional field `memory_refs: tuple[UUID, ...] = ()` as the
   last field of `PlanStep` in `src/desk/state.py` and regenerates
   `src/desk/schemas/case_state.schema.json` and
   `src/desk/schemas/fixed.json`. M5 needs no code change. If M5 merges after
   that change reaches main, then when it merges `origin/main` into its
   branch it regenerates the two fixed schema files with the existing
   generator (check T-GATE-12) and reruns every check. M5 makes no other
   shared-schema change.
2. The owner asks M5 to keep working as before and to keep a living handoff
   file current, because the owner may switch M5 to another model provider
   when the Claude usage limit is reached. The file is
   `.artifacts/handoff/HANDOFF-M5.md` in the assignment directory, ignored by
   Git and skipped by `workflow.py check`, so it is never committed. It is in
   English, short and factual, updated at every checkpoint (after each
   commit, before any long or paid run, and whenever the session pauses or
   waits for the owner), never more than one step behind. It holds where
   things stand, the next steps with exact commands, the state of every M5
   exit check, the owner decisions and spend so far, the binding terms, the
   pitfalls and check commands, and instructions for a next agent (read
   `AGENTS.md` first; record a new AI tool and model with its version in the
   AI-tool inventory evidence before its first commit, check T-LOG-09; use its
   own commit trailer).

## Agent interpretation

- Item 1 changes nothing on this branch now. At the merge of `origin/main`
  before the pull request, if the change is on main, the fixed schema files
  are regenerated with `scripts/fixed_schemas.py` and every check is rerun.
  This branch does not change the state schema or the trace event schema.
- Item 2 is a process duty of this session from now on. The handoff file is
  not evidence and never cites itself as such; the event ledger and the
  committed records stay the source of truth.
- Not granted by the messages: any push, pull request, merge, paid call or
  cloud action, or a decision on the pending M5 questions (the order of the
  T-ADV-03 run against the registry check, and the go-ahead and key file for
  the paid runs).
