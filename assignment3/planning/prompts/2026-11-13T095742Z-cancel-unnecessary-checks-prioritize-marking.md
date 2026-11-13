# Owner Instruction: Cancel Unnecessary Checks, Prioritize Marking M1 to M3

- Captured at (UTC): 2026-11-13T095742Z
- Source: project owner, current conversation user message.
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Relevant milestones: M1, M2, M3.
- Authority: owner instruction.
- Working branch: `a3/m1-m3-acceptance`.

## Translated message

"Cancel the checks that are not necessary, give priority to acceptance, give
priority to marking M1 to M3 as complete."

## Agent interpretation

- The run of NVIDIA, Telegram and Google test calls started a few minutes
  earlier was stopped at once, before any external call was confirmed; no
  process and no file holding a secret was left behind. The Telegram window
  that needed the owner's replies is cancelled.
- A check is necessary for marking only if the ledger cannot close without
  it. The updated open-clause list holds 103 rows that still block M1, M2 or
  M3. They cannot all be met quickly, so marking needs an owner re-decision
  that carries the open rows forward with their text unchanged. The agent
  prepares that record and asks the owner to confirm it; the agent does not
  mark a milestone on its own reading.
- The build of the options accepted in ADR 0034 continues; it does not delay
  marking.
- This instruction reverses, for M1 to M3 marking only, the earlier standing
  preference recorded in ADR 0015 that the deadline never drives scope. The
  grading risk is stated to the owner with the confirmation question.
