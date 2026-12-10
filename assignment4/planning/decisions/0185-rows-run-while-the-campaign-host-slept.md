# ADR 0185: Rows Run While the Campaign Host Slept

- Captured at (UTC): 2026-12-09T09:40:00Z
- Status: accepted. The agent recommends this and adopts it under the owner's
  pre-approval of its recommendations (prompt records 2026-12-08T033305Z,
  2026-12-08T075300Z and 2026-12-08T164000Z).
- Milestone: M11 (sealed evaluation; checks T-GATE-55 to T-GATE-58 and the
  failure-mode report).
- Source: the power log of the campaign host (`pmset -g log`); the rows files
  of pass 2; the owner queue's exit record of the deployed FULL-T pass 2
  invocation; `evals/harness/campaign_run.py` (restart with the same `--out`;
  RunGuard rule R-2 across invocations); ADR 0181 (analysis plan); ADR 0182
  (campaign plan).

## Context

The campaign runners, the owner queue and the local Compose stack run on one
laptop. Its lid was closed twice while the campaign ran, and the laptop slept:

| Sleep (UTC) | Full wake (UTC) | Cause |
|---|---|---|
| 2026-12-08T22:32:31Z | 2026-12-09T01:50:55Z | lid closed |
| 2026-12-09T02:00:33Z | 2026-12-09T09:35:20Z | lid closed |

During a sleep the host wakes briefly for maintenance. The runners then run
for a few seconds at a time, often without a network connection. Effects:

1. The Compose invocations ABL-A2A pass 2 and ABL-MEM pass 2 ran across the
   sleeps. A model call that cannot reach either provider parks its case as
   `dependency_unavailable`. That kind appears in 10 of the 20 ABL-A2A pass 2
   rows and in 54 of the 60 ABL-MEM pass 2 rows. It appears in none of the
   pass 1 rows of either configuration. Four of the 54 began within 25 seconds
   after the full wake, before the network was back.
2. The deployed FULL-T pass 2 invocation exited 1 at 2026-12-09T02:05:50Z
   with a DNS error, during the second sleep. It had delivered and scored 30
   of 120 tasks, and one task was open. The deployed services themselves ran
   in the cloud throughout.

RunGuard rule R-2 refuses a key that another rows file of the same manifest
has already delivered. A held-out task is therefore never delivered twice in
the campaign. Choosing between two runs of a key after seeing their results
would also be a selection the analysis plan does not allow.

## Decision

1. Host-sleep flag. A row is flagged `host_sleep` when its case window, from
   `started_utc` to `finished_utc`, overlaps a host sleep interval. The
   interval runs from a full Sleep entry to the next full Wake entry plus 10
   minutes, to allow for the network to reconnect.
   - The intervals come from the host's power log. They are kept with the
     closing evidence (the file `m11-host-sleep`), with UTC times and causes
     only.
   - Under this rule, all 20 ABL-A2A pass 2 rows and all 60 ABL-MEM pass 2
     rows are flagged; no other rows file has a flagged row so far. The rule
     applies unchanged to rows written later.
2. No rerun. Flagged rows stay as delivered and remain results of record.
   - The primary analysis of ADR 0181 is unchanged.
   - No key is delivered again: R-2 forbids it, and a rerun chosen after
     seeing results would be selection.
3. Sensitivity. Every figure that includes flagged rows is reported twice:
   with all rows, and without the flagged rows. A comparison between
   configurations states which passes each side uses.
4. Latency. Latency statistics leave out flagged rows, because their wall
   time includes the sleep. The report states how many rows were left out.
5. Failure modes.
   - The failure-mode report names a flagged row's park as a host failure:
     the campaign host lost its network.
   - That cause is kept apart from the system's own failure modes.
   - The deployed system's own `dependency_unavailable` parks are a separate
     mode: the primary route's HTTP 429 together with the fallback's HTTP 400
     at the intake reader.
6. Deployed restart. The FULL-T pass 2 invocation is queued again
   unchanged, with the same `--out`. This is the runner's documented
   restart: it settles and scores the open task first, then skips the
   delivered keys. The first attempt's exit record and log are kept for the
   M11 change record.
7. Prevention. The owner is asked to keep the host awake and on power until
   the deployed passes end. A watchdog wakes the agent on a stall, on a low
   battery, or when the owner queue is gone.

## Alternatives

- Deliver the flagged keys again in a new rows file and close the campaign
  on that file. This bypasses R-2 and chooses runs after seeing results.
  Rejected.
- Drop the flagged rows from the primary analysis. This changes the analysis
  plan after the data were seen. Rejected; the sensitivity figures carry the
  same information without that change.
- Report the flagged rows without a flag. That would present a host outage
  as the system's behaviour. Rejected.

## Consequences

- Grading risk: the ABL-A2A and ABL-MEM figures for pass 2 reflect the
  host's outage. The sensitivity figures and the failure-mode report make
  this visible; passes 1 and 3 carry the comparison.
- Technical risk: a further sleep would flag more rows. Prevention depends on
  the owner keeping the host awake.
- Time: the two sleeps cost about 11 hours of wall time. The deployed track
  now ends later. Round 2 remains the first item left unfinished if time runs
  short (ADR 0184 item 5).
