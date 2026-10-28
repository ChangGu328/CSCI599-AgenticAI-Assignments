# Owner Instruction: M8 Is Live; Complete the Full M9 Report; Do Not Rerun Finished Tests

- Captured at (UTC): 2026-10-28T10:24:49+00:00
- Source: the owner, directly in this M9a session.
- Capture mode: English translation of a Chinese message (the repository is
  English-only).
- Relevant milestone: M9 (parts M9a and M9b). Checks T-EVAL-02, T-EVAL-03,
  T-EVAL-04; T-ROUTE-04 and T-PKG-04 as they bear on the report.
- Context: the owner's 07:43:03Z order
  (`2026-10-28T074303Z-order-m7-m6fixes-m8-then-m9.md`) held M9 until M8 is
  complete. Main is now b885b6f (M7 and the M6 fixes merged); `a2/m9-evaluation`
  held at 276a67f, unpushed.

## Instruction (translation)

"M8 has been seen deployed and live. Please start completing the full M9 report.
Do not rerun the tests that have already been done."

## Reading applied in this session

- Start M9b now: the live latency, TTFT, cold-start, and cost-per-query sections of
  `docs/evaluation.md` and the cost analysis, measured on the deployed build.
- "Do not rerun finished tests": the M9a RAGAS run (2026-10-28T06:05Z, commit
  57fb809) is not rerun; it is reported with the evaluated commit and application
  digest, and the difference from the final build is disclosed. Any live
  measurement that M8 has already recorded on the deployed build is reused, not
  repeated. Only measurements that no record covers are made.
- Unchanged by this instruction: provider spend still needs the owner's budget
  approval before any paid call; no push, PR, or merge without the owner's approval
  at that time; no cloud configuration change without approval.
