# ADR 0020: The Owner Keeps the Scope and Counts Every Day as Working Time

- Captured at (UTC): 2026-11-20T01:03:07Z
- Status: accepted. Owner decision, in the owner's words: the scope is not
  narrowed because of the due date itself, and working time includes weekends
  and other rest days. The agent reads the reply as the owner's choice of
  application under the fallback rule, option A of ADR 0019; that reading and
  the consequences below are the agent's.
- Milestone: M0; applies to every later milestone.
- Source: [owner's message](../prompts/2026-11-20T010307Z-keep-scope-every-day-and-process-log-template.md); ADR 0019 and
  `planning/evidence/m0-day-budget-calendar-20261120.json`; ADR 0004; ADR 0011.

## Context

ADR 0019 recorded the due time, counted 15 Monday-to-Friday working days
left, below the threshold of 17 of the fallback rule, and put three options to
the owner with the agent's recommendation, option A. The owner answered that
the date by itself narrows no scope and that working time includes weekends
and rest days.

## Decision

Owner decision:

1. No reduction of scope because of the due date itself.
2. Working time includes weekends and other rest days.

Agent reading of what follows:

3. The owner's choice of application under the fallback rule: the
   accounts-payable exception desk stays, with its five features and A2A
   gated (option A of ADR 0019). The fallback application is not taken.
4. Every day count of the plan is a calendar day: the day budget, the margins
   of ADR 0011, item 4, and the triggers of ADR 0004. Counted that way 21 days
   remain, above the threshold of the rule.
5. The margins in calendar days: release candidate by 2026-12-04, freeze by
   2026-12-06, video recorded by 2026-12-08, upload by 2026-12-09 23:59 PT.
   The schedule of option A meets each with no slack: M0 2026-11-20; M1 and M2
   in parallel, ending 2026-11-22 and 2026-11-23 midday; M3 2026-11-26 midday;
   M4 to M8 2026-12-01 midday; M9 2026-12-03 midday; M10, the release
   candidate, 2026-12-04; M11 and the freeze 2026-12-06; M12 2026-12-09.
6. M1 and M2 run in parallel: in `milestones.json` M2 depends on M0 and M3 on
   M1 and M2. The file changes only with the owner's approval; the change is
   part of option A and is read as approved with it.
7. The triggers of ADR 0004: the A-1 gate on 2026-11-22 stays a technical
   gate (if A2A does not work on Cloud Run, the agent writes the cut record and
   the owner decides). The date triggers (M3 by 2026-11-28 midday, the M7 exit
   by 2026-12-01 midday, the release candidate by 2026-12-04) become report
   points: the agent reports the slip, what more work can recover it, and the
   next cut with its risk; the date by itself cuts nothing, and only the owner
   decides a cut, in a new record.

## Alternatives

- Options B and C of ADR 0019: not chosen.
- Monday-to-Friday counting: replaced by the owner's definition of working
  time.

## Consequences

- Grading risk: the full scope stays, with the highest originality and feature
  count of the three options. There is no slack: a slip that more work does not
  recover lands in the evaluation and the deliverables (30 points between
  them), and the owner then decides what to do; the plan never absorbs it by a
  silent cut.
- Technical risk: with M1 and M2 in parallel, the schema and the grants of M2
  are written before spike A-4 confirms the role setup on Cloud SQL; if A-4
  fails, the grants change. Agent work runs on every calendar day with
  parallel sessions, and the owner's inputs (model keys and the cost go-ahead
  by 2026-11-21, the push and merge approvals, the storyboard review) sit on
  the critical path.
