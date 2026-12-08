# ADR 0172: A First Queue Reload That Ends a Wait Is No Model Wait

- Captured at (UTC): 2026-12-07T03:27:00Z
- Status: accepted; agent decision under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (checks T-GATE-82, T-GATE-83; T-GATE-81 shares the driver).
- Source: run 6 of the fourth T-GATE-82 attempt on the release-candidate-4
  deploy (run m10-g82-06, 9 of 11 beats; runs 1 to 5 passed 11 of 11).

## Context

Run 6 failed one database assertion in beats 4 and 5: "each model-wait cut
holds model-call records of its case". On this run both cases already waited
for approval when their intake returned, and their model calls fell inside
the intake cut. Beats 4 and 5 then reload desk's queue until the case shows
waiting_approval. The first reload already showed it, but on the cloud it
took about a second. evals/release/demo_content.py's wait_for returned that
second as time waited. A cut is recorded for a wait of 1 s or more
(MIN_CUT_SECONDS), so the driver recorded a model-wait cut over a one-second
window with no model call of the case, and the window check failed. Every
page and other database assertion of the run held. The earlier runs' first
reloads took under a second, so no cut was recorded. The fault is the
driver's, not the deployed build's.

## Decision

1. wait_for returns 0 seconds waited when its first reload already ends the
   wait. The case did no model work during that reload, so no cut is
   recorded. A wait that needs a second reload is measured and cut as
   before.
2. tests/test_m10_demo_content.py gives the test double a page-load time
   and adds a test with 1.2-second loads. With the old wait_for, that test
   fails with the same assertion as run 6; with the fix, every beat passes
   and beat 5 cuts nothing.
3. evals/release/ goes into no image (deploy/build_context.py), so the
   release candidate stays a4-m10-rc-4 and nothing is redeployed. T-GATE-82
   passes with at least 19 of 20 runs, so the fourth attempt goes on. Run 6
   is kept and counted as its one failed run. Runs 1 to 6 ran the driver of
   commit 6b04166f. The fix is on disk from 03:26Z, so runs 7 to 20 run it;
   the attempt's evidence names both drivers.

## Alternatives

- Restart T-GATE-82 from run 1: about three more hours of deployed runs, but
  the pass rule already allows one failed run, and the failure shows nothing
  wrong with the release candidate.
- Raise MIN_CUT_SECONDS: a slower page load would still cut a wait with no
  model work, so the window check could still fail.
- Drop the window check: it is what ties each cut to the model calls it
  removes for T-GATE-83, so it stays.

## Consequences

- Grading risk: low. The failed run is kept and counted, the driver change
  and the run it took effect from are recorded, and the deployed build is
  untouched. If a second run fails, the attempt fails and T-GATE-82 restarts
  from run 1.
- Technical risk: low. The change only drops cuts of waits that ended on
  their first reload, and a test covers it.
