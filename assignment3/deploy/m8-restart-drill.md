# M8 restart drill on the deployed instance (T-REL-05)

Status: prepared, not run. Nothing in this file has been run against the
instance. The tool is `scripts/m8_restart_drill.py`; its offline tests
(`tests/test_m8_restart_drill_script.py`) use test doubles only.

## The 48-hour window runs: do not run a cycle now

The 48-hour window has run since 2026-11-15T09:20:57Z. A cycle stops and
starts the instance, which voids the window (`AGENTS.md`; TEST_PLAN Section
13). Whether, when and how the restart drills run now is ADR 0081 Q20. The tool
refuses a live `cycle` unless `--outside-window` is given; `teach` is a chat
turn (normal use) and needs no such flag. During the window, the planned
restarts every three hours (ADR 0018) are logged with their stop, start,
restore and first-job lines; they give restart and recovery evidence of the
frozen build, but they are not the `gcloud beta run instances stop` and `start`
method that T-REL-05 names.

T-REL-05 (M8 criterion): 5 restarts with `gcloud beta run instances stop` then
`start`; after each, describe, `/health`, a memory recall, the job list and a
local turn; 5 of 5 restarts end in state running with `/health` 200; memory, job
list and (laptop on) local inference verified after each; restart duration
recorded with its 95th percentile.

## What one cycle does

1. `GET /health`: the boot ID before the stop.
2. `gcloud beta run instances stop csci599-a3 --region us-west2 --quiet`, then a
   value-free describe, then `gcloud beta run instances start ...`. Both gcloud
   commands block until the operation ends.
3. One pause of 90 s for the boot, then describe and `GET /health` (200, a new
   boot ID).
4. Memory recall in a new conversation: "What is my drill code word? Answer
   with the word only." The word was taught once before cycle 1 by the `teach`
   command; it is synthetic (`quillfern-` plus random hex).
5. A local turn, "What is 12 times 9?": the reply holds 108 and a `route_result`
   line of source `api_server` shows `servedModel` `gemma4-a3:e2b-mlx` (laptop
   on; with `--laptop off` the local check is left out of the verdict and says
   why).
6. A cloud turn, "Explain step by step why the sky is blue.": a reply. This is
   the T-REL-08 clause "3 of 3 restarts followed by a successful cloud turn",
   counted from the same cycles if the owner accepts the restart sharing of
   ADR 0081 Q16.
7. Log reads: the `boot_complete` line of the new boot (restart duration), the
   heartbeat lines around the stop (heartbeat gap), the `registration` lines of
   the state sync (exactly `a3-briefing`, `a3-recap` and `a3-watcher`, and a
   summary with 0 errors: the job list), and the `restore` lines.

The cycle passes when the instance is running, `/health` answers 200 with a new
boot ID, the word is recalled, the job list is exact, the local turn is served
by Gemma (laptop on), the cloud turn answers, and the restart duration could be
read.

## Durations

- `restart_seconds`: from the stop command to the `boot_complete` log line of
  the new boot (log time minus the laptop clock; both are NTP-synchronised).
  The summary reports its 95th percentile (nearest rank: for 5 cycles, the
  largest value). This is the number M9 uses for the heartbeat gap allowance of
  a planned restart slot (TEST_PLAN Section 13: the 95th percentile plus 120 s,
  never above 600 s).
- `command_seconds`: the time the two gcloud commands took.
- `heartbeat_gap_seconds`: the last heartbeat before the stop to the first one
  after it, when the instance writes heartbeat lines (kind `heartbeat`).

Assumptions to confirm with ADR 0070 before the run: the log kinds
`boot_complete` and `heartbeat`; that the state sync runs the job registration
at every boot and logs it with kind `registration`; that a chat request without
history is a new conversation for the API server.

## Preconditions

The preconditions 1, 2, 5, 6 and 7 of `deploy/m8-fault-drills.md` (M7 done and
the interfaces compared, the owner's M8 go-ahead, the restart-cadence switch
paused, the lock note, a healthy baseline with the laptop on), and the same
environment variables.

## Commands

```sh
python3 scripts/m8_restart_drill.py teach --word quillfern-<6 hex> --live --confirm teach
python3 scripts/m8_restart_drill.py cycle --index 1 --word quillfern-<6 hex> --live --confirm cycle-1 --outside-window
python3 scripts/m8_restart_drill.py cycle --index 2 --word quillfern-<6 hex> --live --confirm cycle-2 --outside-window
python3 scripts/m8_restart_drill.py cycle --index 3 --word quillfern-<6 hex> --live --confirm cycle-3 --outside-window
python3 scripts/m8_restart_drill.py cycle --index 4 --word quillfern-<6 hex> --live --confirm cycle-4 --outside-window
python3 scripts/m8_restart_drill.py cycle --index 5 --word quillfern-<6 hex> --live --confirm cycle-5 --outside-window
python3 scripts/m8_restart_drill.py summary --results .artifacts/m8/restart
```

Without `--live` each command prints its plan and runs nothing. One invocation
is one cycle; the tool never waits inside a loop. Results go to
`.artifacts/m8/restart/` (Git ignores `.artifacts/`). After each cycle, wait for
the result line before starting the next; if a cycle fails, stop and record it.

## Other restart checks of M8 that use the same cycle

- T-MEM-13 part (a): three consecutive cycles, each with a local-routed request
  that must succeed with the Gemma tag in the log. Cycles 1 to 3 above meet the
  method if the owner accepts the restart sharing (ADR 0081 Q16); otherwise run
  three more cycles with `--index 6` to `8`.
- T-REL-08 (M8): 3 of 3 restarts followed by a successful cloud turn; the cloud
  turn of each cycle. Its other clauses (the refreshed `auth.json` snapshotted
  within 10 s; the Google re-authorization picked up within 60 s with 0
  restarts) are not part of this tool: the second is the restore step of fault
  drill F07.
- GT-08: teach a fact, restart, ask in a new conversation; the grader-task tool
  points to one cycle of this tool.
- T-MEM-01 (persistence drill): teach, confirm the fact in the bucket snapshot,
  restart, recall, read the restore line; then once more with the local state
  directory wiped before the start. Whether a stop and start of the instance
  already starts from an empty container file system depends on the M7 storage
  design (ADR 0070); the wipe step is written there and is not part of this
  tool.

## Not covered by this tool

- T-MEM-13 part (b): `kill -9` of the gateway right after a briefing delivery
  and before the next snapshot, 3 trials, 0 duplicate briefings. Cloud Run
  instances offer no shell; the mechanism is ADR 0081 Q9 (proposed: a one-shot
  control object in the state bucket read by the supervisor). Until the owner
  decides and the mechanism exists, this part cannot run.
- T-REL-04: one deployed stop with the stop, snapshot and exit lines read; the
  shutdown cells of the fault drills and every cycle here make such stops, and
  the lines are in the results.
