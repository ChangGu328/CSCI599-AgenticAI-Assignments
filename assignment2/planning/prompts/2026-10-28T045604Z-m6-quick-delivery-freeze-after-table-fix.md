# Owner Decision Relayed: Quick Delivery; M6 Freezes After the Table Fix and the Harness Test Fix

- Captured at (UTC): 2026-10-28T04:56:04.611888+00:00
- Sources (three messages from the coordinating session, received in this order):
  1. 04:26Z: the Mac was on battery; keep the load light, run only targeted tests and
     the table probe, and skip full suites until AC power is confirmed (this message
     reached this session after its full v11 suite had already run);
  2. 04:51Z: AC power confirmed; normal work and full suites resume;
  3. the owner's decision of 2026-10-28T04:54:42Z relayed by the coordinator, recorded
     in `quick-delivery-freeze-deploy-approval-record-20261028T045442Z.md` in the
     coordinator's notes folder (sha256
     `4cc5f9895664a2c4b4530abc918aeaeb567851683e9e36cca8d046e2416c5ad7`, checked when
     read; a2-m6 commits it; cited here, not copied).
- Capture mode: the owner chose the options in Chinese; the cited record is the
  coordinator's reviewed English rendering. Everything else paraphrases the
  coordinator's English messages.
- Relevant milestone: M6 (freeze point); the follow-up page fixes; M8.
- Authority: owner decision (question 1 of the 04:54:42Z record); coordinator
  instructions for this session.
- Working branch: `a2/m6-ui-fixes`, head `e9899d2` when captured.

## Owner decision cited (question 1 of the 04:54:42Z record)

"Prioritize quick delivery" (the coordinator's translation). M6 freezes once the major
table fix and the harness test fixes are in; the minor findings (2 to 8 of the review of
`f1816c4..416dca7`) are fixed after the freeze, with regression tests, before the M8
freeze. Stated risk: M6's local held-out result applies to the build before those minor
fixes, and the records say so.

## Instruction for this session (paraphrase)

1. The freeze head holds only finding 1 (linear tables, bounded columns, the
   100,000-character timing test, the ReDoS probes rerun) and the harness test fix, with
   the full checks run; report it at once, without items 2 to 8.
2. Items 2 to 8 continue afterwards in new commits on the same branch, without rewriting
   history; they reach main as a separate follow-up PR after the M6 PR, before M8 deploys.

## Effect

- The freeze head is this record's commit, on top of `e9899d2`: code at `c3221ce`
  (finding 1) and `802ff9b` (harness), docs at `566a1b1`, full checks v11 at `566a1b1`
  (exit 0); nothing of findings 2 to 8 is in it.
- Findings 2 to 8 start after this report, each reproduced first and with a test that
  fails before its fix.
