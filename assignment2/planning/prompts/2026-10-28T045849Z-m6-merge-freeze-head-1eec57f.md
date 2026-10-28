# Coordinator: Merge the Freeze Head 1eec57f, Freeze on the Verdict, Then Runs 1 to 3

- Captured at (UTC): 2026-10-28T04:58:49Z
- Source: one message from the coordinating Claude Code session, received by this
  M6 session at about 04:58Z. The owner said "deliver M6 first"; the owner's freeze
  point is recorded in `2026-10-28T045442Z-quick-delivery-freeze-deploy.md`.
- Capture mode: the coordinator's English text, paraphrased below.
- Relevant milestone: M6.
- Authority: the owner's decisions of 04:53:11Z and 04:54:42Z, relayed and sequenced by
  the coordinator.

## Instructions

1. a2-m6-ui's freeze head is `1eec57f760ae6f187a39db9eb5fc7e24b208b2dc`: the table
   fix, the harness-test fix, and the null-limit wording only. Merge it now with a
   merge commit (no rewrite), then run the combined offline set and the table timing
   probe.
2. The coordinator runs its export check and a quick hybrid review of
   416dca7..1eec57f in parallel. Freeze the moment it sends the verdict, expected in
   about 15 to 25 minutes.
3. Right after the freeze record is committed, send the coordinator its commit SHA.
   The coordinator then places suite A (`heldout-m6-local-a.json`, sha256
   f06befb47b99379b33a034ea0d691a5b1f6a40ac2264db31310f5a0ecb86427d) and its isolation
   record in a hand-off folder. Then start runs 1 to 3, in parallel where they do not
   interfere, under the approved caps and per-turn checks.
4. During the runs the coordinator reviews the frozen code. Have the completion
   record, the exact-head check set, and the draft PR comment ready the moment the
   runs finish.
