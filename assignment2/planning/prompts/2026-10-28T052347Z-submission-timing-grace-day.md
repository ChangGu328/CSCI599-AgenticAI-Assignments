# Owner Decision: Use a Grace Day and Submit After Everything Is Complete

- Captured at (UTC): 2026-10-28T05:23:47.277Z, the time of the owner's answer in the
  coordinating session.
- Source: the project owner, directly in the coordinating session. The decision
  follows the owner's 23:45:48Z choice to decide submission timing near the due time.
- Capture mode: the owner chose an option written in Chinese. This record is a
  reviewed English rendering of the question and the chosen option.
- Relevant milestone: M10 (submission).

## State reported to the owner before the question (about 05:25Z)

- M0-M5 merged on main (d528e58).
- M6 frozen at faf028b (05:21Z); suite A released; paid runs starting.
- M6 page follow-up fixes in progress.
- M7 review fixes done (4831671); its gate waits for the M6 merge.
- M8 preparation in progress; the owner still has to create the Secret Manager
  secrets.
- M9a ready (2791609); its paid run waits for the M6 merge.
- M10 preparation done (83c816a); its final gate comes after M8 and M9.
- No Section 5 deliverable was on main yet. The coordinator estimated full
  completion at about 10:00-12:00Z.

## Question

Question (rendered): how should submission be arranged? The recorded due time is
06:59Z (23:59 PDT), and full completion is estimated at about 10:00-12:00Z. Only
the owner knows the grace-day rules and whether Brightspace allows resubmission.

Selected option (rendered): "Use a grace day and submit after everything is
complete". The option said: continue the full process, and submit after everything
is done, including M10's packaging and release manifest. The owner must confirm
that at least one grace day is available. The only grading risk is the late
policy.

Options not selected:
- "Submit a snapshot before the due time, then the complete version later".
- "Decide at 06:30Z".

## Effect

- No snapshot submission at the recorded due time.
- Work continues through M6 to M10 under the owner's quick-delivery priority, with
  no scope or gate change (ADR 0004).
- The owner submits the final ZIP and URL on Brightspace. Using a grace day is the
  owner's own action.

## Why this record is outside the repository

The coordinator does not commit. The M10 work unit commits this record unchanged,
and its submission checklist cites it.
