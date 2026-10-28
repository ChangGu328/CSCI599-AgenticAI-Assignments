# Coordinator Instruction: M6 Has Merged; Merge Main and Run the M7 Gate, Then Run B

- Captured at (UTC): 2026-10-28T05:51:34.184797+00:00
- Source: the coordinating Claude Code session, as a cross-session message to this
  M7 session at about 05:5xZ. It relays facts and owner decisions recorded elsewhere;
  this session did not see the owner's exchanges.
- Capture mode: paraphrase of the coordinator's English message. The owner decisions
  it mentions are recorded by the sessions that captured them (M6's records on
  `main`); this record does not restate their wording.
- Relevant milestone: M7 (its exit gate, ADR 0050 decision 3). Requirements DEP-03,
  DEP-10, UI-08, SEC-01; checks T-CON-01, T-CON-02, T-SEC-02 (image part).
- Working branch: `a2/m7-container`, head `4831671` when captured.

## Facts relayed (paraphrase)

- M6 is on `main`: PR #31 merged at 2026-10-28T05:49:21Z as
  `02d9a38eb3ddf4fb9c38979cb49d8d2d898fd11f` (parents `d528e58` and `ff037d5`), with
  the application code identical to the frozen `faf028b`.
- The owner decided, in a fork of the coordinating session (05:41:24Z), to merge the
  frozen code first, and confirmed it to the coordinator at 05:49:18Z.

## Instruction (paraphrase)

1. Fetch, then merge `origin/main` into `a2/m7-container` with a merge commit (no
   rebase); resolve a `STATUS.md` conflict by regenerating it.
2. Run the full M7 gate on the merged code: T-CON-01, T-CON-02 (the offline suites in
   the image), and the T-SEC-02 image part, on linux/arm64 and linux/amd64, plus the
   run scenarios. The strict `stream-at-sigterm` scenario must now pass against M6's
   K8 fix.
3. Then keyed run B, pre-approved at a USD 0.60 cap (owner decision
   2026-10-27T23:33:27Z, question 4; battery rule 2026-10-28T03:00:29Z): the M5
   8-turn live set against the container built from the merged code, with the
   per-turn checks. The Mac is on AC power.
4. Update the completion record and `STATUS.md`, run the exact-head check set, write
   the draft PR comment, and report the head. Use the owner's hybrid review depth.
   This session's reading (an interpretation, not the owner's words): the review
   depth M6's freeze records call a "quick hybrid review", an export check plus a
   focused review by the coordinator, instead of the full multi-agent review.
5. M8's deploy waits for this merge, so M7 is on the critical path.

## Effect

- This session merges `origin/main`, rebuilds both platforms from the merged code,
  reruns every M7 check, runs B under its cap and guard, and records the outcome.
  No push, PR, or merge: those stay with the coordinator.
