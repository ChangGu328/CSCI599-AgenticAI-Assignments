# Coordinator Decisions: P13 to P15 Approved; Freeze Sequencing; the M4 Wording Nits

- Captured at (UTC): 2026-10-27T23:36:50.861058+00:00
- Source: the coordinating Claude Code session, in three messages received by this
  M6 session between about 23:30Z and 23:36Z (one resends its 22:2xZ reply that had
  not arrived). No owner words; the owner's decisions of 2026-10-27T23:33:27Z are in
  `2026-10-27T233327Z-m6-m7-budget-r24-firestore-approval.md`.
- Capture mode: the coordinator's English text, paraphrased below.
- Relevant milestone: M6. Items P13, P14, P15 of ADR 0040; checks T-SEC-03, T-UI-06,
  T-LIVE-03, T-STATE-01.
- Authority: coordinator decisions under the owner's standing delegation (changes
  outside M6's planned modules need the coordinator's OK).

## P13 to P15: approved, under the P1 to P12 conditions

Each change needs a test that fails on d528e58, a probe rerun where one exists, a
recorded regression power, and fault-matrix coverage where it applies.

- P13: an unreadable index directory must not cost `/health` its per-component
  report. Test both an unreadable index directory and a read-only root (the
  Assignment 1 read-only deduction case).
- P14: one provider's open circuit shows in `/health` as that provider degraded; HTTP
  stays 200, with a degraded state where the plan says so. The page's health panel
  must still read correctly; `static/` is not edited here: if the page needs a
  change, a note goes to the coordinator for session a2-m6-ui.
- P15: the stored final answer is scrubbed with the same redactor before it is
  checkpointed. Every other stored channel (agent results, subtasks, tool outputs) is
  checked and any stored unscrubbed is reported. T-SEC-03 gains a "state store"
  clause under this session's ADR (TEST_PLAN edits within the coordinator's approval).

## Sequencing and other instructions

- The freeze covers the application sources, so it includes the merged page code: it
  happens only after `a2/m6-ui-fixes` is merged, once the coordinator reports that
  branch's head verified.
- The evaluator works with or without the judge (the owner later approved the judge).
- Nothing paid runs and Firestore is not touched live until the coordinator relays
  the owner's answer; the live Firestore check further waits for the coordinator's
  confirmation that the owner's ADC file exists.
- R24 option B (owner, 23:33:27Z): this session writes the T-UI-06 definition into
  TEST_PLAN under its ADR, with the numbers from its note (at least 5 token frames for
  any answer of 200 characters or more; the first token frame sent before the
  final-answer provider stream ends, by server timestamps; trace frames from the first
  second of the turn). Session a2-m6-ui builds the page progress lines.
- The final list of `state_load` and `state_save` statuses and error kinds after P1,
  and the memory Notes line, go to the coordinator for a2-m6-ui's wording.
- The withdrawal of the page work (15c6f94, withdrawn by the forward commit 333b2c4)
  is accepted; the coordinator verifies it in its next export check.

## The M4 offline checks v3 wording nits (from the coordinator's M4 review)

The record calls the T-ORCH-04, T-MCP-02, and T-MCP-03 runs a "replacement run", and
gives 12 instead of 13 failing tests. This session checks both against the record and
corrects them with a superseding record.
