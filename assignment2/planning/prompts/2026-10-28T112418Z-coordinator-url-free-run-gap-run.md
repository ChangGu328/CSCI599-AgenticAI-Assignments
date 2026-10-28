# Coordinator Instruction: URL Free; Run the Approved M9b Gap Run Once

- Captured at (UTC): 2026-10-28T11:24:18+00:00
- Source: the coordinating Claude Code session, as a cross-session message to this
  session, written about 11:2xZ (the coordinator's time).
- Capture mode: paraphrase of the coordinator's English message, with quotes.
- Relevant milestone: M9 (part M9b). Checks T-EVAL-02, T-EVAL-03, T-EVAL-04,
  T-ROUTE-04.
- Approval it releases: `2026-10-28T104138Z-m9b-live-gap-run-approval.md`.

## Instruction (paraphrase)

- "URL free: M8 is done." Start the approved gap run now, once, exactly as the
  10:41:38Z record says (25 turns, sequential, cap USD 1.50).
- The settled service: `https://csci599-a2-ir4mkrsy5a-wl.a.run.app`, revision
  `csci599-a2-00004-czm`, image `sha256:4bed118e...` (unchanged since the first
  deploy), minScale 1, maxScale 3. The owner decided at 11:09:56Z to keep one
  instance warm for grading, so these turns run warm; label them warm steady-state
  latency. Cold figures come only from M8's min-0 cold record.
- M8 records to read with `git show` on `a2/m8-cloud-run` at d7197f8, under
  `assignment2/planning/evidence/`: `m8-live-cold-20261028.json` (T-LIVE-06 and
  GT-01, one sample per entry path, at min 0); `m8-live-durable-phase1-20261028.json`,
  `m8-live-durable-phase2-20261028.json`, `m8-redeploy-record-20261028.json`;
  `m8-heldout-suite-b-live-20261028T111329Z.json` (suite B, spent, readable now; it
  ran on revision 00002-ngw); `m8-settled-service-20261028.json` (the final
  settings); `m8-live-spoof-20261028.json` and
  `m8-live-browser-t-live-02-20261028.json` if needed.
- When the run is done, record it unchanged and report the spend; then continue the
  M9 report. No push, PR, or merge.

## Effect on the work

- The gap run starts once from a clean tree with the runner at the approved content
  (sha256 6bb46121..., equal to 00d9406). Its report is written outside the
  repository first, so the run's own record does not mark the tree dirty, and is
  then copied into `planning/evidence/` byte for byte.
- `docs/evaluation.md` labels these turns warm steady-state latency (the service has
  one warm instance); cold figures come from M8's cold record only.
