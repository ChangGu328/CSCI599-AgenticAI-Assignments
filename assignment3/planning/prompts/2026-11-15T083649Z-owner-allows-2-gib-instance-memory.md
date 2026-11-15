# Owner Instruction: The Instance May Use 2.0 GB

- Captured at (UTC): 2026-11-15T08:36:49Z
- Message time: arrived while the agent was redeploying, between the clock
  readings 2026-11-15T08:29:25Z and 2026-11-15T08:36:49Z.
- Source: project owner, typed directly in the session that holds the M7
  branch.
- Capture mode: faithful English translation from Chinese, made by the agent.
- Relevant milestone: M7 (T-DEP-01, T-DEP-05; ADR 0012).
- Authority: owner decision on sizing and cost.
- Working branch: `a3/m7-deploy`.

## Translated message

"You may expand the storage to use 2.0 GB."

## Agent interpretation

- The Cloud Run instance has no separate disk size: its writable container
  disk is held in memory. The only sizing setting that the message can mean
  is the instance memory, today 1 GiB; the agent reads it as permission to
  raise the memory to 2 GiB.
- ADR 0012 and the rows T-DEP-01 and T-DEP-05 allow 2 GiB "with the measured
  reason recorded". The agent therefore measures the memory of the running
  instance first and raises it to 2 GiB with that measurement as the reason;
  the cost (about USD 0.2 more per day, estimated) stays inside the M7
  pre-approval of ADR 0072.
- Not read into the message: any other resource change, a change of CPU, or a
  change of the bucket.
