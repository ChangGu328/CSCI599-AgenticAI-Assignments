# ADR 0074: Start the 48-Hour Window on the Frozen M7 Candidate; Heartbeat; Memory Size

- Captured at (UTC): 2026-11-15T08:50:00Z
- Status: accepted. The priority (start the window first, and it must stay
  valid) is the owner's decision in words
  (`planning/prompts/2026-11-15T084220Z-owner-prioritizes-a-valid-48-hour-window.md`);
  the permission to use 2.0 GB is the owner's
  (`planning/prompts/2026-11-15T083649Z-owner-allows-2-gib-instance-memory.md`).
  The way both are carried out below is an agent proposal adopted under the
  owner's general approval (ADR 0072).
- Relevant milestones: M7, M8, M9.
- Source: the two prompt records above; `planning/TEST_PLAN.md` Section 13;
  ADRs 0018, 0050, 0070, 0073.
- Decision ID: ADR-0074.

## Context

The window acceptance test (TEST_PLAN Section 13) needs from the running build
a heartbeat every 60 s, both as a structured log line and as a bucket object,
with the uptime, the boot id and the status of every dependency. The image had
none. Its preconditions also name M8 complete and a 6-hour preliminary soak
(T-MEM-15) before the start time is recorded. A production change after the
start voids the window, and the due date leaves about one window.

## Decision

1. Last production change before the window: the heartbeat and the resource
   lines are added to the supervisor (`heartbeat` every
   `A3_HEARTBEAT_SECONDS`, default 60; `resources` every 600 s with the
   cgroup memory and CPU counters, because Cloud Run exports no memory or CPU
   metric for instances). The heartbeat object is created under
   `evidence/heartbeat/<UTC date>/` with `ifGenerationMatch=0`; it is the only
   object the supervisor writes. The state prefix keeps its single writer,
   the sync daemon (ADR 0050); T-MEM-03 "the sync process is the only bucket
   writer" is read for the state prefix.
2. That build is deployed, checked briefly on the instance (health, a local
   and a cloud turn, the heartbeat lines and objects, three or more restarts
   for the restart duration), and frozen: Git commit, lockfile hashes, image
   digest, public skill commit and a value-free instance description, stored
   as evidence. Then the window starts: the start time is read from the clock,
   the restart switch of ADR 0018 is enabled (every 180 minutes at minute 37)
   and an external probe of `/health` only is created.
3. The first 6 hours of the window serve as the preliminary soak of T-MEM-15,
   with its criteria (0 heartbeat gaps above 180 s, 0 duplicate or missed
   deliveries, peak memory under 80 % of the allocation). If they show a
   defect that needs a production change, this window is declared void in a
   record and a new window starts after the fix.
4. M8 checks that need no production change (grader tasks, the held-out
   suite, the timed video dry run, chat and seed traffic) run during the
   window as normal use. Checks that need one (fault drills that change a
   secret version or an IAM binding, deliberate stops) do not run inside the
   window; they are run after it or re-decided by the owner in a record.
5. Memory: the instance moved to 2 GiB before the start (2026-11-15T09:08Z,
   memory-only instance update; same image and build id). Measured reason
   (ADR 0012, T-DEP-01, T-DEP-05): the sandbox exposes no cgroup memory files,
   and the summed resident memory of the container's processes was 408 MiB at
   70 s of uptime and 527 MiB (51 % of 1 GiB) after three chat turns at 2.4
   minutes; Hermes' session state grows with use over 48 hours, and an
   out-of-memory kill during the window would cost a restart with a heartbeat
   gap close to the 180-s limit. The first rule of this point (move above
   60 %) was tightened by the owner's later instruction that the window must
   not need a re-run (`planning/prompts/2026-11-15T085814Z-owner-window-first-and-no-rerun.md`).
   The summed resident memory counts shared pages once per process, so it is
   an upper bound.

## Alternatives

- Soak 6 hours first, then start (the plan as written): not chosen; it delays
  the end of the window by 6 hours for the same evidence, against the owner's
  priority. If the soak part fails, both orders end up starting the window
  after the fix.
- Let the sync daemon write the heartbeat objects: not chosen; it changes the
  M5 daemon and its tests minutes before the freeze.

## Consequences

- Grading risk: M8 is not complete when the window starts, and the soak runs
  inside the window; a reader of the plan sees the order changed. This record
  is the disclosure; the window evidence itself keeps every rule of Section 13.
  A defect found during the window cannot be fixed without voiding it.
- Technical risk: the release candidate has had about 30 minutes on the
  instance. The fault drills of M8 move after the window. A second bucket
  writer exists for one prefix.
- Cost: unchanged from the M7 report, plus about USD 0.2 per day if the
  memory moves to 2 GiB; heartbeat objects cost cents.
