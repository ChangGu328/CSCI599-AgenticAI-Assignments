# Request: Audit M1 to M3, Then Clean Up the Records First

- Captured at (UTC): 2026-11-11T23:27:23Z
- Message times: the audit request arrived earlier in the same conversation
  (about 2026-11-11T23:0xZ, not recorded exactly); the clean-up instruction
  arrived shortly before this capture.
- Source: project owner, current conversation user requests.
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Relevant milestones: M0, M1, M2, M3; readiness of M4 and M5.
- Authority: explicit user instruction.
- Working branch: `a3/m0-m3-ledger-cleanup`, created from `origin/main` at
  `83f54cc`.

## Translated requests

1. "Check the current M1 to M3 progress of Assignment 3. The status still shows
   all of them as pending. Report the current leftovers and assess whether M4
   and M5 can start."
2. After the agent's report and its recommendation to open a small clean-up
   branch before M4 and M5: "Clean up first."

## Agent interpretation

- Request 1 was a read-only audit. Its result is summarized in
  `planning/evidence/m0-m3-progress-audit-20261111.json`.
- Request 2 accepts the scope the agent proposed in its report: record the merge
  outcomes of pull requests 45 to 47, update stale documents, add the Tavily key
  to the prerequisites table and the credential-expiry ledger, and write
  decision records for the M1 spikes that were moved to later milestones and
  for the M2 deviations from the plan rows.
- Not authorized by this instruction: push, pull request or merge of this
  branch; marking any milestone complete; any cloud action, live check or
  spend; code changes to the router or the skills (the missing total deadline
  and the privacy and long-context ordering were proposed as a separate fix
  branch); any decision that belongs to the owner (ADR 0016, the due time,
  conflict C8, the NVIDIA NIM fallback).
