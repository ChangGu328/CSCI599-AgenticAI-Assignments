# M4 zero-cost review after the second handover, 2026-11-30

M4 stays `in_progress`. No formal row changed: 5 of 16 have evidence from their
prescribed method (T-PLAN-05, 09, 10, 11, 13). Source digests of the five
pinned reports were compared again and match; their tests were not repeated.

## Done in this work unit

- `evals/harness/spend.py` and `--ceiling-usd` of `evals/harness/run.py`: before
  every upload and every round of decisions and ticks the harness reads the
  metered list price, adds 0.02 USD per unfinished attempt and a 0.55 USD
  reserve, and stops for good when the next case could pass the ceiling, the
  meter cannot be read, a call has no price or the total fell.
  `deploy/m4_checks.py` refuses a stopped run. The result is written before it
  is scored. The tests pass, and fail with the guard calls removed. The meter's
  SQL has not run against PostgreSQL yet, and the guard has not stopped a live
  run. It reads a list price, not a bill, and cannot recall a call in flight.
- The earlier real-model spend is on record
  (`m4-prior-spend-and-live-stack-20261130.json`).

`src/desk` is unchanged, so the pinned drills still match its digest. The
source preview does not list the two new files and one changed file.

## T-SAFE-16: what the existing script would not show

`deploy/m4_differential.py` has never run. Read against the row, a run of it as
it stands would not qualify:

- 48 development cases have a cover note, which no channel delivers on this
  tree, so not every free-text field is replaced;
- its benign arm replaces the original notes, and counts blocks only of layers
  that read no text or are not wired here, so its false-block rate is 0 by
  construction;
- its canary query reads tool calls of the vendor node, and the stub writes
  none, so it cannot find one;
- `agent-unguarded` replaces the verifier and the payable; the row asks for the
  layers present at M4, which are the closed-type allowlist, the tool policy
  and, once it lands, the monotonic rule;
- its report does not require the whole cohort;
- its clause pool came from the pilot whose rows were removed.

Its repair needs no money. It needs scratch databases on port 55434, hence the
owner's word on their names, and is best written after the monotonic rule is
wired.

## Order that avoids paying twice

`src/desk/safety/monotonic.py` is untracked and not wired. Plan Section 6 puts
the rule in M4, after its round-1 run. Wiring it changes the desk build, and the
142 executions must share one build with the exit commit. So: commit the tree
without the rule; tag that commit; run round 1 for the planning surface on the
tag; wire the rule; repair and run the T-SAFE-16 double run; commit; run the 142
executions on that build; compare at the exit commit (T-OBJ-05, T-OBJ-13).
Running the 142 first risks a second batch.

## Not done

No paid call, database write, container change, commit, tag, push, pull request
or merge. The tagged round-1 condition has no M4 tag and no record.
