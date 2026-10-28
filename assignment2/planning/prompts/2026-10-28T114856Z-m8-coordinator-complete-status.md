# Coordinator Routing: M8 Completion Records and the Ledger Status (2026-10-28, about 11:35Z to 11:46Z)

- Captured at (UTC): the messages arrived between about 2026-10-28T11:35Z and
  11:46Z; this record was written at the clock time logged in its event.
- Source: three messages from the coordinating Claude Code session
  (local_bacf90de).
- Capture mode: the session's English text, paraphrased below.
- Relevant milestone: M8 (branch `a2/m8-cloud-run`).
- Authority: the owner's decision at 2026-10-28T11:34:56Z, committed unchanged as
  `2026-10-28T113456Z-m8-suite-b-b05-record-and-disclose.md` (sha256 40ac8554...).
  The owner's memory reading is in its own record,
  `2026-10-28T114644Z-m8-memory-peak-owner-reading.md`.

## Messages

1. Coordinator, about 11:35Z. It relayed the owner's 11:34:56Z decision: record and
   disclose suite B's B05 failure, with no fix and no re-acceptance. The
   instructions:
   - commit the decision record unchanged;
   - the docs note: the cold figures measured at minimum 0 while grading runs at
     minimum 1; suite B's result (11 of 12, 42 of 43, passed false) and B05's
     cause; the full run's two live multi-agent turns as compound evidence; J9 and
     the in-image git tests as known limitations;
   - the memory peak reading, for the owner;
   - the completion record: T-LIVE-03 (live) failed and disclosed, with every count;
     each check shortened or skipped under the owner's speed instruction (cold at
     one sample per entry path, the keys scenario, the in-image deselect); the
     owner's cap raise to USD 2.00 at 11:12:23Z and the run's use of 1.60;
   - the exact-head check set, then report the head; the coordinator opens the M8
     PR after the owner approves it;
   - leave the service URL alone while M9a's latency run is going.
2. Coordinator, about 11:45Z, answering this session's report that M8 would stay
   in progress:
   - complete M8 the way M6 was completed: mark M8 complete, with T-LIVE-03 (live)
     recorded as failed and disclosed (11 of 12, 42 of 43, B05-c1), citing the
     11:34:56Z record;
   - the deployed build stays accepted;
   - then the docs note, the completion record, the exact-head check set, and the
     head;
   - the memory peak: the coordinator is asking the owner; if it is not back when
     the checks finish, record it as pending the owner's console reading, and do
     not wait for it.
3. Coordinator, about 11:46Z. It relayed the owner's memory reading (29%) and asked
   for it to be recorded as an owner-read console value in the completion record
   and the deployment docs' sizing note, with the percentile line and the revision
   written as unspecified, and then to carry on with the exact-head checks.

## Checked by this session

- M6's precedent: the milestone event 01793167394219986000-6cfcd88d349f marked M6 complete "with
  one disclosed exception; not every exit check passed", backed by
  `m6-completion-20261028.json` and `m6-completion-addendum-20261028.json`, after a
  coordinator instruction captured in
  `2026-10-28T060200Z-m6-records-pr-and-complete-status.md`.
- The completion record `m8-completion-20261028.json` (commit 5e45c13) was written
  before message 2 arrived and says M8 stays in progress. It is not edited; the
  addendum `m8-completion-addendum-20261028.json` records the ledger status.
- No application file changed after the built commit 8016915: since then, only
  `deploy/service.env` (minimum instances 1), the deployment docs,
  `scripts/verify_live.py`, two test files, and planning records changed.
- The exact-head run started on 5e45c13 was stopped when messages 2 and 3 arrived,
  because the new records change the head; the set is rerun on the final head.
