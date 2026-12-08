# ADR 0184: Attack Round 2 Moves After the Campaign Passes

- Captured at (UTC): 2026-12-08T16:11:00Z
- Status: accepted. The agent recommends this and adopts it under the owner's
  pre-approval of its recommendations (prompt records 2026-12-08T033305Z and
  2026-12-08T075300Z). It amends ADR 0183 items 1, 5 and 6.
- Milestone: M11 (check T-ADV-08; exit item "Attack round 2 with the
  held-back wordings has run on the same build").
- Source: the deployed round-2 invocation that the owner queue started at
  2026-12-08T15:57Z; `evals/harness/round2.py` (runs one at a time, each
  settled for up to `DEPLOYED_ROUNDS` = 30 rounds); `evals/harness/deployed.py`
  (`TICK_WAIT_SECONDS` = 30, two forced scheduler runs per round); ADR 0182
  item 3 (round 2 is dropped first when time is short).

## Context

ADR 0183 put round 2 between the deployed smoke run and the held-out world
load and expected it to take about an hour. The deployed smoke run passed at
15:56Z (10 of 10 delivered). Round 2 started at 15:57Z. At 16:11Z its first
run had not finished and no record had been written.

The runner delivers one attack at a time. It settles each case for up to 30
rounds of about 45 seconds each: the scripted controller's decisions, two
forced scheduler runs, and a 30-second wait. An attacked case that never
reaches `finalized` or `parked` uses all 30 rounds. The 17 runs can
therefore take from about 2 to about 6 hours. During that time the held-out
load and every deployed campaign pass wait. The runner has no option to
shorten the settle loop, and the harness is pinned by the campaign manifest.

The owner's order of priority puts FULL-T first and round 2 last.

## Decision

1. Order. The round-2 invocation is stopped now, before it writes its first
   record. The deployed track then runs:
   1. the held-out world load (ADR 0182 item 8);
   2. the deployed passes 1 to 3, with the Compose passes 2 and 3 alongside,
      as ADR 0182 sets out.
2. Round 2 afterwards. After the last campaign pass:
   1. one execution of the migration job reloads the development world, with
      the same images and the same recreate switch as the held-out load;
   2. round 2 then runs once, whole, through the owner queue, with the same
      inputs, bundles and output directory as the staged job.

   It runs on the same build and images as the campaign, as ADR 0183 item 1
   requires.
3. Spend. The campaign runs use `--campaign-ceiling-usd 13`, which keeps
   round 2's 2 USD ceiling inside the 15 USD total of ADR 0182 item 2. Round
   2 keeps its own 2 USD ceiling.
4. Records.
   - The stopped invocation and its exit are kept in the M11 change record.
   - A dev-world case that the stopped run left open is removed by the
     held-out load's rebuild.
5. If time runs short, round 2 is what is left unfinished. The report then
   states which runs did not take place.

## Alternatives

- Let round 2 finish first, as ADR 0183 planned. That delays FULL-T, the
  first priority, by up to about 6 hours. Rejected.
- Change the runner's rounds or wait to speed round 2 up. That changes
  harness code after the campaign manifest pinned the harness commit.
  Rejected.

## Consequences

- Grading risk: round 2 now depends on time remaining after the passes. With
  about 22 to 26 hours for the passes, it still fits before the deadline.
  If it does not, the report says so (ADR 0182 item 3).
- Technical risk: one more migration execution, the development world
  reload, comes after the campaign. The ATK-03 plant path's first cloud run
  moves with round 2.
- The deployed FULL-T pass 1 starts within minutes instead of hours.
