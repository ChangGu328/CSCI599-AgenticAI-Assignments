# ADR 0011: Due Date, Grace Days and the Full-Marks Priority

- Captured at (UTC): 2026-11-19T07:28:17Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: open. Full marks is the owner's statement in the start request. That
  full marks outrank the date is a standing instruction according to the
  owner's project notes and is to be reconfirmed. The due date, the time, the
  time zone and the number of grace days left are not known to the agent and
  must come from the owner. The items of the Decision section are proposed
  until then.
- Milestone: M0; affects the order and the dates of every later milestone.
- Source: [start request](../prompts/2026-11-19T070919Z-start-a4-read-handout-plan-first.md);
  handout Section 6, "by the due date (see Brightspace calendar)".

## Context

The owner requires full marks. The handout gives no due date; it points to the
Brightspace calendar. It has no late clause of its own.

According to the owner's project notes, Assignments 2 and 3 were each submitted
within one grace day after the due time. According to the Assignment 3 records
as read by a review agent, that handout allowed two grace days across all
assignments with a 30 percent penalty after them. If both are right, no grace
day is left. Neither statement was verified against the syllabus; both are
listed in `planning/evidence/m0-earlier-assignment-facts-20261119.json`.

The plan's day budget (plan Section 11.4) needs about 22 working days for five
features and about 20 for four. Whether that fits depends on the due date.

## Decision

Proposed:

1. Full marks take priority over the date. The agent cuts nothing for time: no
   scope, no check and no deliverable. When a milestone is late the agent
   reports it and proposes the next cut in the order of ADR 0004 with its
   grading risk; only the owner decides a cut, in a new decision record.
2. Until the owner says otherwise, the due time is treated as hard: the plan
   assumes no grace day and aims to upload one full day before the due time.
3. The owner is asked to read the Brightspace calendar and the Assignment 4
   page and to state: the due date, the time of day, the time zone, the late
   rule, and whether any further Assignment 4 document or announcement has been
   posted. This is the first owner answer, before ADR 0003 is accepted: if
   fewer than about 17 working days remain, the agent recommends the fallback
   application of ADR 0003 and the owner decides. The answer is recorded in a
   new decision record.
4. The milestone dates in the plan are written relative to the due time T
   until that record exists: the release candidate is cut at least 6 working
   days before T, the freeze is at least 4 before, the video is recorded at
   least 2 before, and the upload is at T minus 1 day.

## Alternatives

- Assume a date from the academic calendar: rejected. According to the
  Assignment 3 records read in this work unit, the year, the time of day and
  the time zone of that due date were agent assumptions that later records had
  to settle.
- Plan around a grace day: according to the owner's project notes the owner
  rejected this in an earlier assignment, and one is probably unavailable now.

## Consequences

- Grading risk: the largest schedule risk is a late upload with no grace day
  left, where the earlier handout's 30 percent penalty would dwarf every other
  risk in this plan. The one-day margin exists for that reason. A due date that
  leaves fewer days than the budget forces the choice of item 3 before any
  application code is written.
- Technical risk: the video, the slides and the reports depend on a frozen
  build. The freeze follows the sealed passes and attack round 2 on the release
  candidate; a fix-and-rerun cycle falls between the release candidate and the
  freeze, inside the 2 days budgeted for M11 (plan Section 11.5).
