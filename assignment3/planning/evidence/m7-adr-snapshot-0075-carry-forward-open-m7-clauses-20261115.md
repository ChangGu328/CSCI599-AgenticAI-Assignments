# ADR 0075: Open M7 Clauses Carried Forward; Unfixable Defects Disclosed; M7 Marked Complete After CI

- Captured at (UTC): 2026-11-15T10:15:00Z
- Status: accepted. An agent proposal in the form of ADRs 0035 and 0054,
  adopted under the owner's general approval of every M7 recommendation
  (ADR 0072 points 2 and 3) and the owner's rule that the 48-hour window must
  not need a re-run
  (`planning/prompts/2026-11-15T085814Z-owner-window-first-and-no-rerun.md`).
- Relevant milestone: M7; targets M8, M10.
- Source: ADR 0072; ADR 0074; `AGENTS.md` (window rules, release linkage).
- Evidence: `planning/evidence/m7-acceptance-20261115.json` (every exit-list
  item and carried row with its status and target).
- Decision ID: ADR-0075. Re-decides the exit of M7. Changes no pass criterion.

## Context

M7 has 38 exit-list items. On the frozen candidate: 19 pass, 17 are partly
met, 2 were not run (T-REL-05, T-ROUTE-19). Two partly met items contain a
measured miss: T-DEP-02 (the node does not keep its machine name across
restarts) and T-ROUTE-15 (one first turn after a boot took 69.8 s, above the
45 s cold limit). Of the 25 ADR 0035 rows carried to M7, 10 pass, 5 are
partly met, 7 were not run and 3 are missed (rows 34, 36 and 58: machine name
and stale nodes). Of the 10 M5 rows, 6 pass, 3 are partly met and 1 was not
run. Of the ADR 0048 points that name M7, point 4 was re-decided by ADR 0071,
point 8 passes, and points 7 and 10 are carried.

The 48-hour window started at 2026-11-15T09:20:57Z on the frozen candidate
(ADR 0074). `AGENTS.md` says a production change after the window starts
voids it and needs a new window before submission, and that the agent stays
running and unchanged until regrades close. The due date leaves no room for a
second window. ADR 0035 says M7 cannot be marked complete while a clause
carried to it is open; ADR 0072 point 3 says a clause that cannot pass in M7
is reported plainly and carried forward or re-decided in a record.

## Decision

1. M7 is marked complete after the Assignment 3 offline verification passes
   on the pull-request head. For M7 this sets aside the ADR 0035 consequence
   quoted above, as ADR 0072 point 3 provides. Every open clause keeps its
   text and pass criterion and moves to the target named on its row in the
   acceptance record. A carried clause is not a passed clause.
2. Targets.
   - M8 during the window: clauses that close with normal use or owner
     actions and no production change (Telegram from the owner's account and
     from a second account, the 6-hour run, 24 hours of scheduled slots, a
     token refresh, the routing sample of T-ROUTE-23). Laptop-side checks
     (Ollama stop and start, a cloud turn with Ollama stopped) change nothing
     on the instance and may also run during the window.
   - M8 after the window: clauses that need a deliberate stop or a secret or
     IAM change (T-REL-05, the stop of T-REL-04, the absent-secret start,
     fault drills) and the owner's clean-browser grader run. A deliberate stop
     is not a production change but is outside the allowed operations of
     `AGENTS.md`, so the owner decides before it runs, with the grading risk
     stated.
   - M10: the Process Log clause of T-INT-01, the T-SEC-12 verification
     finding, the EXDEV fallback test, and the residual risk of ADR 0071
     point 1 in the security audit.
3. Unfixable on the graded build, disclosed instead of carried to a fix. A fix
   for these would change the image, which voids the window:
   - the Tailscale node state is not snapshotted (the supervisor's extra-file
     name `tailscaled.state` fails the `a3_state` name rule), so each boot
     registers a new node: T-DEP-02 "3 consecutive restarts keep the same
     machine name" and T-DEP-16 rows 34 and 58 are recorded as missed;
     row 36 "0 stale duplicate nodes" can still be met at grading time if the
     owner removes the stale nodes after the window, when the switch is paused
     and no new node appears;
   - the sandbox exposes no CPU counter, so the T-DEP-01 6-hour CPU average
     is not measurable on this build; the memory part of T-DEP-01 is met
     through the 2 GiB decision (ADR 0074 point 5).
   The README states both under "Deployment (M7)".
4. The runtime account keeps `roles/logging.logWriter` on the project, one
   role beyond the T-DEP-13 list. The code writes logs to standard output
   only and never calls the Logging API, so the role is unused by the code.
   Removing it during grading is an IAM change outside the allowed
   operations, and a mistake would cost the log evidence. It is disclosed
   rather than removed.
5. `AGENTS.md` counts the run-now command as normal use, but the agent sends
   no run-now trigger during the window, and T-PRO-12's remaining two of
   three triggers run after it. An extra out-of-schedule delivery inside the
   window would have to be told apart from the scheduled runs in the job
   reconciliation of Section 13. The owner may still use run-now; each use
   is then listed in the reconciliation.

## Alternatives

- Fix the node-state name and add a CPU counter now and start a new window:
  not chosen; the owner ruled out a re-run, and a new 48-hour window would
  end after the due date.
- Keep M7 open until every clause closes: not chosen; most open clauses need
  the window itself, deliberate stops after it, or M10 work, so M7 would stay
  open until the end and block the M8 records.

## Consequences

- Grading risk: the Process Log shows M7 marked complete with 17 partly met
  items, 2 not run, 2 measured misses inside partly met items and 3 missed
  carried rows. A reader may see acceptance loosened for schedule; this
  record and the acceptance file are the disclosure. The machine-name miss
  and the missing CPU average stay in the graded build and in the README. The
  release linkage (commit, image digest, instance, window) stays intact
  because nothing that enters the image changes after the freeze.
- Technical risk: each planned restart adds a stale tailnet node (about 16
  in the window); local routing does not depend on the node name. The CPU
  budget of ADR 0012 cannot be shown with a number for this build.
- Cost: none beyond the running deployment.
