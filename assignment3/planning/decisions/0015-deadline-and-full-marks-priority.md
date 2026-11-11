# ADR 0015: Deadline and Full-Marks Priority

- Captured at (UTC): 2026-11-11T10:03:05.821957+00:00
- Status: accepted. Owner-stated: the deadline is November 17 with one grace day,
  and full marks are strictly required. Agent assumptions: the year (2026, read
  from the current date; the owner stated no year), the time of day and the
  timezone. Agent inference: the latest start of the 48-hour window.
- Relevant milestone: M0; affects M1-M10.
- Source: [full marks required](../prompts/2026-11-11T100258Z-start-a3-planning.md),
  [deadline and grace day](../prompts/2026-11-11T100302Z-enable-ci-deadline-oauth-impact.md).
- Decision ID: D14.

## Context

The owner requires full marks and stated the due date in the conversation. The
owner's standing instruction from Assignment 2 is that the date is recorded and
never drives scope or process.

## Decision

- Due date: November 17 as stated by the owner, read as 2026-11-17. The owner
  did not state a year, a time or a timezone. The plan
  assumes 23:59 US Pacific (2026-11-18T07:59Z); this is an assumption to confirm
  against the course site.
- One grace day is available. Using it is the owner's decision.
- Full marks take priority over the date. Scope, checks, milestones, and the
  evidence process are not cut, merged, or weakened for time.
- Consequence to plan around: the 48-hour window, followed by export, the
  performance report, the video, the final audit, and packaging, must start by
  about 2026-11-15.
- Progress is reported against milestones; unfinished checks are stated plainly;
  when to submit is the owner's decision.

## Alternatives

- A compressed process (fewer spikes, merged milestones, a shorter soak):
  rejected by the owner's standing priority.
- Submitting on the due date regardless of state: not decided here; the owner
  chooses at that time with the unfinished checks listed.

## Consequences

- Grading risk: the largest risk in the plan is the calendar. About four days
  remain for M0 to M8 before the window must start, while Assignment 2 needed far
  longer under the same process. Running out of time would mean a late submission
  or unfinished checks; cutting scope is not available as a remedy. The 48-hour
  window is fixed-length and a void window (plan Section 3.8) costs two more
  days.
- Technical risk: owner prerequisites with lead time (accounts, sign-ins,
  consent screen, the instructor's answer on restarts) are on the critical path;
  they are listed in the implementation plan, Section 9, so they can start at
  once.
- Credentials must outlast the regrade period, whose end date is not yet known
  (credential-expiry ledger).

## Amendments

- 2026-11-11T10:34:15Z, M0 review, before any ledger event referenced this record: the year is now listed among the agent assumptions; the owner's words were
  "November 17" and "one grace day".
