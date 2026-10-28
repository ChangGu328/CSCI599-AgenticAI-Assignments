# Coordinator Instruction: Merge Main 9ee9a38 and Recheck the Image Content

- Captured at (UTC): 2026-10-28T07:31:48.301135+00:00
- Source: the coordinating Claude Code session, in a cross-session message to this
  M7 session at about 07:3xZ. It relays an owner decision recorded elsewhere; this
  session did not see the owner's exchange.
- Capture mode: paraphrase of the coordinator's English message. The owner decision
  is quoted only as the coordinator relayed it, and this record does not restate
  its wording.
- Relevant milestone: M7 (completion record update). Requirements DEP-03, DEP-10,
  UI-08, SEC-01; checks T-CON-01, T-CON-02, T-SEC-02 (image part).
- Working branch: `a2/m7-container`, head `c7c1c8c` when captured.

## Facts relayed (paraphrase)

- The owner pre-approved the push, PR, and merge of M7 at 2026-10-28T07:10:00Z. The
  approval has three conditions:
  1. the latest `main` is merged in;
  2. the full export check passes at the exact head;
  3. the coordinator's review finds no blocking or major issue.
- `main` is now `9ee9a3843052fb86746e2ace3721a57c6a615c3b`. On top of `02d9a38` it
  adds PR #32 (M6 records) and PR #33 (page follow-up fixes). The only code changes
  are in `static/`, the page tests, and docs, plus planning records.

## Instruction (paraphrase)

1. Merge `origin/main` into `a2/m7-container` with a merge commit (no rebase).
   Regenerate `STATUS.md` if it conflicts.
2. The image now carries new `static/` files, so rerun the container checks that
   depend on image content:
   - T-CON-01;
   - the context and upload allowlists;
   - the linux/arm64 build;
   - the T-SEC-02 layer and SQLite scan;
   - the in-image offline suite;
   - the `no-keys`, `read-only`, and `stream-at-sigterm` scenarios.
3. Do not redo the amd64 emulation or keyed run B. The server code is unchanged since
   the gate, and M8 rebuilds the final image anyway. The record says so.
4. Run the exact-head check set, update the completion record, and report the head
   with a path to the PR comment draft.
5. Push nothing. The coordinator does the push, PR, and merge.

## Effect

- This session merges `9ee9a38`, rebuilds the linux/arm64 image from the merged code,
  and reruns the listed checks.
- A completion addendum supersedes the completion record where the image content
  changed. It states that the amd64 runs and run B are not repeated, and why.
- No push, PR, comment, or merge happens from this session.
