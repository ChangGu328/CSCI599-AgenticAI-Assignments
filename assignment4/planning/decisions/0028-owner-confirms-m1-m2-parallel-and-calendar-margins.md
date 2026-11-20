# ADR 0028: The Owner Confirms M1 and M2 in Parallel and the Calendar-Day Margins

- Captured at (UTC): 2026-11-20T08:13:42Z
- Status: accepted. Owner decision.
- Milestone: M0 (corrections before the merge); the schedule of M1 to M12.
- Source: [owner's reply](../prompts/2026-11-20T081015Z-owner-confirms-m1-m2-parallel-and-calendar-margins.md);
  ADR 0011 item 4; ADR 0017 item 11; ADR 0019 item 7; ADR 0020.

## Context

ADR 0019 item 7 and ADR 0017 item 11 reserved two points for the owner's
approval: running M1 and M2 in parallel, which changes `planning/milestones.json`,
and relaxing the margins of ADR 0011 item 4. ADR 0020 adopted both as the
agent's reading of option A, and `planning/milestones.json` was changed in
commit `e00fe30`. The pre-merge review of pull request 68 found that documents
presented the two points as the owner's choice.

## Decision

The owner confirms both points. M1 and M2 run in parallel: M2 depends on M0,
and M3 on M1 and M2. The margins of ADR 0011 item 4 are counted in calendar
days: release candidate by 2026-12-04, freeze by 2026-12-06, video by
2026-12-08, upload by 2026-12-09 23:59 PT.

## Alternatives

- Run M2 after M1 again: M2 would start only after the spikes, which the
  schedule of ADR 0020 has no room for.
- Keep the margins of ADR 0019 item 2 (release candidate 2026-12-02, freeze
  2026-12-04): two days fewer for the feature milestones.

## Consequences

- Grading risk: none new; the schedule of ADR 0020 stands, with no slack.
- Technical risk: M1 and M2 need two streams of work at once, and the margins in
  calendar days leave less buffer before a due time that allows no late
  submission (ADR 0023).
