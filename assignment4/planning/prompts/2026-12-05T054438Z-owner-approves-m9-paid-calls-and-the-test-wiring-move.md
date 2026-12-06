# The Owner Approves the M9 Paid Calls and the Move of Test-Only Wiring

- Captured at (UTC): 2026-12-05T05:44:38Z
- Source: the owner, in this M9 session; answers chosen on two questions the
  agent asked in Chinese.
- Capture mode: faithful English translation of the questions and of the
  options the owner chose.
- Capture note: the answers arrived shortly before this clock reading.
- Milestone: M9 (checks T-GATE-97, T-ADV-14, T-SAFE-03 to T-SAFE-12, T-SAFE-15).
- Authority: explicit owner decision.
- Working branch: `a4/m9-safety`.

## Translated request

Question 1, as asked: "M9 needs paid model calls (Haiku 5.5; measured in M7
and M8, 60 sessions cost about USD 0.27): T-GATE-97 reruns the seven
cross-feature rows on the merged build with the pinned model, one live
evaluation case per guardrail layer, and one rerun of ATK-02 on the M9 commit
to show the hidden-text scan in effect. All on the local Compose stack, no
cloud resource; expected total at most USD 3.00 at list price; can be stopped
at any time; nothing to undo. Grading risk: without them T-GATE-97 cannot
pass and M9 cannot complete. Technical risk: low (local, capped). Approve?"

The owner chose: "Approve the USD 3.00 cap (recommended)", whose option text
read: "Run the live checks of M9 on the local Compose stack, total at list
price at most USD 3.00; ask again before going over."

Question 2, as asked: "T-SAFE-15 literally requires that ablation and
baseline wiring exist only in the test tree. Today switches in src/ such as
A4_CASE_WIRING=baseline, A4_MEMORY_ABLATION, A4_VENDOR_CONTACT=disabled,
A4_PLANNER_DOUBLE, A4_A2A_KILL_POINT and A4_READER=layout reach the
production image. A subagent is moving this selection logic under tests/,
packed only into an evaluation image; the production image ignores these
variables and reports them on health. Grading risk: without the change
T-SAFE-15 fails a literal reading. Technical risk: medium, since the Compose
check scripts of M3 to M8 must use the evaluation image and may regress; unit
tests and one Compose smoke run verify it. Agree with this direction?"

The owner chose: "Agree, move it to the test tree (recommended)", whose option
text read: "The production image holds no ablation, baseline, double or fault
injection selection; the evaluation image also packs the wiring under tests/."

## Agent interpretation

- Approved: paid model calls of M9 on the local Compose stack only, up to USD
  3.00 at list price in total, for T-GATE-97, one live evaluation case per
  guardrail layer and one rerun of ATK-02 on the M9 commit. The agent asks
  again before the total would exceed USD 3.00.
- Approved: the production images carry no test-only wiring; an evaluation
  image adds the wiring kept under tests/.

Not granted: any cloud action or redeploy, any push, pull request or merge, a
lock change, or a change to the M3 shared types, the state schema or the
trace event schema.
