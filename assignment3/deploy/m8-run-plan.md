# M8 run plan: deployed acceptance and code freeze

Status: a plan, not a record. Nothing in it has run. The design is ADR 0080;
the open owner questions are ADR 0081. The deployed runs are serial on the one
instance `csci599-a3`; a destructive step never overlaps another session's
live check (lock note `m8-live-lock.md` in the shared notes folder).

## The window started on 2026-11-15T09:20:57Z

The 48-hour window started (relayed by the coordinating session) before the
M8 evidence run, the freeze record and the preliminary soak below. While it
runs, nothing may deploy, update, stop or restart the instance or change a
secret or an IAM binding. What that means for this plan:

- May run during the window, after the cost report and the owner's M8
  go-ahead (ADR 0081 Q1), as normal use: step 2 (Telegram and API turns, the
  owner's approved send), steps 3 and 4 (grader tasks; GT-08 uses a planned
  restart of the window), step 9 (the held-out run), step 10 (video rehearsals,
  with the restart switch paused by the owner first), run-now of the briefing
  and recap, the laptop-side parts of step 1, and read-only reads (the freeze
  record from describes).
- Waits for the owner's answer to ADR 0081 Q20: steps 5 to 7 (restart drills
  and the 44 fault drills; the tools refuse them without `--outside-window`).
- Superseded: step 8 (the frozen build is the one at the window start), steps
  11 and 12 (the window is now the long run; no preliminary soak ran).

## Gates before any live M8 step

1. M7 reports its own deployed checks finished, and ADR 0070 is compared with
   the interface constants of `scripts/m8_common.py`.
2. The agent reports the cost (what is called, the expected cost, the budget
   used, how it is removed) and the owner gives the M8 go-ahead (ADR 0081 Q1).
3. The clauses that ADR 0035 carries to "before the M8 evidence run" are met
   or re-decided: 53 of 69 were open on 2026-11-15
   (`planning/evidence/m8-carried-clauses-judging-20261115.json`); they close
   through ADR 0081 Q3 to Q6 and Q17 to Q19.

## Serial order (estimates; no check is cut to fit them)

| Step | What | Tool or procedure | Owner present | Estimate |
| ---: | --- | --- | --- | --- |
| 1 | Laptop session: T-ROUTE-15 rerun under recording conditions, T-SEC-13 exposure check, T-ROUTE-20 outputs, the D4 local turn near 30000 tokens (ADR 0035 row 12) | to be written (ADR 0081 Q4, Q5) | yes | 45 min |
| 2 | Short deployed check of ADR 0035 rows 26, 30 and 42 | to be written (ADR 0081 Q18) | yes (Telegram, `/approve_send`) | 20 min |
| 3 | Grader tasks GT-01 to GT-26, laptop on | `deploy/m8-grader-tasks.md` | yes (Telegram, calendar, mail) | 90 min |
| 4 | Grader tasks GT-01 to GT-26, laptop off (ADR 0081 Q7) | `deploy/m8-grader-tasks.md` | yes | 90 min |
| 5 | Restart drill T-REL-05 (5 cycles; also T-MEM-13 a and the T-REL-08 restarts if ADR 0081 Q16 is accepted) | `deploy/m8-restart-drill.md` | no | 40 min |
| 6 | T-ROUTE-19: 10 stops and starts of Ollama, timed on `/health` and in the routing log | to be written (ADR 0081 Q3, NEW-I) | no, if NEW-I is allowed | 25 min |
| 7 | Fault drills F01 to F11, 44 cells, destructive ones last, F07 last (Google renewal) | `deploy/m8-fault-drills.md` | yes for owner steps | 4 h |
| 8 | Freeze candidate: commit, image digest, instance description recorded | to be written | no | 15 min |
| 9 | Held-out suite, once laptop on and once laptop off (sealed by another session) | ADR 0081 Q14 | yes | 2 h |
| 10 | Three timed video rehearsals | `deploy/m8-video-dry-run.md` | yes | 75 min |
| 11 | Preliminary soak 6 h (laptop off, also T-REL-10 if ADR 0081 Q16 is accepted); T-DEP-12 metrics; T-MEM-15 | to be written | no | 6 h |
| 12 | Freeze record; the 48-hour window may start only after step 11 passes | to be written | no | 15 min |

A fix at any step makes a new candidate; the checks that the fix can affect
are run again, and a held-out suite that was exposed is never rerun as
acceptance (TEST_PLAN Section 14).

## Coverage of the M8 exit list by the prepared tools

Prepared now (offline-tested against test doubles, not run):

- T-REL-01: `scripts/m8_fault_drills.py`.
- T-REL-05, and the cycles of T-MEM-13 part (a) and the T-REL-08 restarts:
  `scripts/m8_restart_drill.py`.
- GT-01 to GT-26, and through them parts of T-PRO-04, T-PRO-10, T-ROUTE-08,
  T-DEP-10, T-DEP-06 and T-SKILL-02: `scripts/m8_grader_tasks.py`.
- T-ROUTE-18 and the command of video step 10: `scripts/m8_routing_log.py`.
- T-VID-01: `scripts/m8_video_timer.py` and `deploy/m8-video-dry-run.md`.
- The judging of the carried clauses: the evidence file named above.

Not prepared yet (each needs a procedure or a runner before the live run):
T-ROUTE-15 (the latency runner of step 1), T-ROUTE-17 (a tally of the deployed
routing log: 10 local and 10 cloud turns, 5 reasons, 3 sources), T-ROUTE-19
(step 6), T-ROUTE-20, T-ROUTE-22 (preliminary routing-correctness measurement),
T-SEC-05, T-SEC-06 and T-SEC-08 (the deployed attack and token runs), T-MEM-05,
T-MEM-06 and T-MEM-07 (probes, preference and the Telegram-to-web recall),
T-PRO-05, T-PRO-06, T-PRO-07, T-PRO-08 and T-PRO-12 (deployed job history and
run-now deliveries), T-PRO-13 (seed schedule, ADR 0081 Q11), T-REL-03, T-REL-04,
T-REL-06 (restart switch rehearsal), T-REL-07, T-REL-10, T-MEM-01, T-MEM-08,
T-MEM-11, T-MEM-12 (M8 part), T-MEM-13 part (b) (ADR 0081 Q9), T-MEM-15,
T-DEP-12, T-DEP-16, T-SEC-13 (ADR 0081 Q5), T-SEC-21 (ADR 0081 Q12), T-SUB-09
(another session; ADR 0081 Q14) and T-DOC-03 (the checks on the M8 pull
request).
