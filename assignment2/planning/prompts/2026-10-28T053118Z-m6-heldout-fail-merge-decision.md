# Owner Decision: Record the Failed Local Held-Out Run Unchanged, Merge M6, Fix in a Follow-Up

- Captured at (UTC): 2026-10-28T05:31:18.789Z, when the owner answered in the
  coordinating session.
- Source: the project owner, directly in the coordinating session.
- Capture mode: the owner chose an option written in Chinese. This record gives a
  reviewed English rendering of the question and the option chosen.
- Relevant milestones: M6 (T-LIVE-03 local), the follow-up PR, and M8.
- Amends: `m6-merge-preapproval-record-20261028T052733Z.md`. That pre-approval
  required held-out suite A to pass. It did not, so the coordinator stopped and asked.

## Facts given to the owner

M6 run 1 (held-out suite A, on the frozen build faf028b) failed by the suite's own
rule:
- 9 of 12 cases passed, and 42 of 45 criteria.
- Spend was USD 0.604 of the USD 1.60 cap.

The three failing criteria:
1. **A01-c4.** This is an evaluator gap, not a system failure. The criterion needs a
   /health reading taken just before turn 1, but the frozen evaluator gives the judge
   only the readings taken after each turn.
2. **A04-c2.** The PEP 572 summary did not say the feature arrived in Python 3.8. It
   made no false claim.
3. **A08-c1.** The PEP 498 answer named f-strings but not Python 3.6.

The result is recorded unchanged. Under the held-out protocol, any code change made
because of this result turns suite A into regression evidence, and a fresh suite is
needed for acceptance. The sealed suite B is that fresh suite, and it is reserved for
M8 live.

## Question and selected option

The question asked what to do.

The owner selected "Record it as it is, merge M6, fix the problems later". The
option said:
- merge M6 after run 2 and the coordinator's review pass;
- state in the completion record that T-LIVE-03 (local) failed, and why;
- fix both problems in a follow-up PR: answers and summaries carry the key PEP
  metadata (for example the Python version), and the evaluator gap is closed;
- that PR merges before the M8 freeze, and M8's suite B is the final acceptance;
- stated risk: M6's records carry one disclosed failed check.

Not selected: "Fix first, refreeze, then run a fresh suite". That meant unfreezing,
fixing, refreezing, a new independent suite C (Claude Code spend of about USD 3-5),
and a held-out rerun (about USD 0.60). It would delay the M6 merge by about 1 to 1.5
hours.

## Effect on the pre-approval

The 05:27:33Z pre-approval still covers the push, PR and merge. Condition 2 (suite A
passes) is replaced by "suite A's result is recorded unchanged and disclosed as
failed, with its causes". Every other condition stands:
- runs 2 and 3 complete within their caps;
- the other M6 exit checks pass;
- M6's exact-head checks pass;
- the coordinator's export check and review find no blocking or major issue.

## Why this record is outside the repository

The coordinator does not commit. M6 has not produced its final head yet, so the M6
work unit commits this record and the pre-approval record unchanged before that head,
and its completion record cites both. The coordinator's PR comment also cites this
decision.
