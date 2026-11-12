# ADR 0026: The Deadline Is in Pacific Time

- Captured at (UTC): 2026-11-11T23:41:55Z
- Status: accepted. Owner-stated: the deadline is in Pacific Time. Still an
  agent reading: the year and the time of day. Amends ADR 0015; its priority
  rule is unchanged.
- Relevant milestone: M0 owner gate; affects M8 to M10.
- Source: [hyphen and Pacific deadline](../prompts/2026-11-11T234155Z-hyphen-attribution-and-pacific-deadline.md).
- Decision ID: D26. Amends D14.

## Context

ADR 0015 recorded the due date as November 17 (owner-stated) and assumed the
year 2026, the time 23:59 and US Pacific time. The M0 owner gate asked the
owner to confirm the year, the due time and the timezone.

## Decision

1. Owner-stated: the timezone of the deadline is Pacific Time. On 2026-11-17
   that is Pacific Standard Time, UTC-8.
2. The owner answered a question that named the assumption "2026-11-17 23:59
   Pacific" and replied only that the deadline is PT. The plan therefore keeps
   2026-11-17 23:59 Pacific, equal to 2026-11-18T07:59Z, as the working
   deadline. The year and the time of day are not in the owner's own words;
   the owner checks them against the course site before upload
   (`SUBMISSION_CHECKLIST.md`).
3. Nothing else in ADR 0015 changes: full marks take priority over the date,
   and the 48-hour window must start by about 2026-11-15.

## Alternatives

- Treat the whole assumption as confirmed: rejected; the owner stated only the
  timezone.

## Consequences

- Grading risk: if the course site shows an earlier time of day, the working
  deadline is late by that difference; the pre-upload check exists to catch it.
- Technical risk: none.
