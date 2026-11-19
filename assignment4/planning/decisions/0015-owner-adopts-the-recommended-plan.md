# ADR 0015: The Owner Adopts the Recommended Plan

- Captured at (UTC): 2026-11-19T17:06:35Z
- Status: accepted. Owner decision: the owner answered "Adopt it" to the
  question "Adopt the recommended plan (accounts-payable exception desk,
  decisions 0002 to 0014)?". What each adopted record means in practice is the
  agent's reading, listed in the Decision section.
- Accepts: ADR 0002, 0003, 0004, 0005, 0006, 0007, 0008, 0009, 0010, 0011, 0012, 0013, 0014
- Milestone: M0; applies to every later milestone.
- Source: [adoption](../prompts/2026-11-19T170635Z-adopt-the-recommended-plan.md).

## Context

The agent put thirteen records to the owner, each proposed or open, together
with a plan and a list of six items that needed the owner. It said that the due
date was the first answer it needed and that the other items could be adopted
in one sentence or adjusted one by one. The owner chose the button "Adopt it".
The reply gave no due date.

## Decision

Owner decision: decisions 0002 to 0014 are adopted as proposed.

Agent reading of what the adoption covers and what is still needed:

| Record | Adopted | Still needed from the owner |
| --- | --- | --- |
| 0002 | No application file from an earlier assignment, with the stated exception for the two process documents | Whether process documents enter the submission archive (ADR 0016, proposed) |
| 0003 | The application: an accounts-payable exception desk | The due date. If fewer than about 17 working days remain when it is known, the agent reports that and recommends the fallback application; the owner decides |
| 0004 | The claim list, the claim rule and the cut order | A cut still needs the owner's decision in a new record |
| 0005 | The architecture; its spike items stay assumptions until M1 | Nothing now |
| 0006 | The route order and the bake-off; the suggested cap of USD 45 for paid model calls is read as adopted | An NVIDIA developer key; which billed key may be used; the cap is confirmed again before the first paid run |
| 0007 | The alternative deployment topology and PostgreSQL as the one store | A go-ahead with the cost before any cloud resource is created; recommended: ask the instructor how the topology is read |
| 0008 | The evaluation and safety method | Nothing now |
| 0009 | The workflow file and the root pointer update, read as the approval of that root change on its own branch | A push, a pull request and a merge each still need the owner's word |
| 0010 | Option A, the recommended one: the printed attribution format with the long dash, one exemption in the ASCII check, and a target of zero attribution lines | Nothing now |
| 0011 | Items 1 to 4: full marks before the date, the due time treated as hard, a one-day margin, dates relative to the due time | The due date, time, time zone, late rule and any new course document |
| 0012 | The review intensity as proposed | Nothing now |
| 0013 | An individual submission, and the process-log rules | The owner says so if the submission is a team; the owner locates the "Academic Integrity template" |
| 0014 | Identity and authentication on every edge | Nothing now |

Not covered by this decision:

- ADR 0001, whose proposed changes to the process and whose table of the
  origin of each priority still await the owner. The question named 0002 to
  0014.
- Whether to push the branch and open a pull request.

Not granted by this decision: creating a cloud resource, calling a paid
service, creating an account or publishing anything. Each needs the owner's
go-ahead under the cost rule.

Consequence for the milestone: M0 cannot be marked complete while the due date
is missing. The other open M0 items do not depend on it and proceed.

## Alternatives

- Item-by-item answers: offered in the same message; the owner chose the group
  adoption.
- Waiting for the due date before the application is accepted: this was the
  order the agent had asked for (ADR 0011, item 3). The owner adopted first.
  The agent proceeds on the adopted application and keeps the fallback rule.

## Consequences

- Grading risk: (a) the application is accepted before the due date is known.
  If the window turns out shorter than the day budget, a late switch to the
  fallback costs more than an early one would have; the agent asks for the
  date again in its next message and keeps the work of the remaining M0 items
  usable for either application where it can. (b) The individual submission
  and the spend cap are adopted by a general approval, not in the owner's own
  words; a wrong reading of the first would change the expected scope. (c) The
  alternative topology keeps its literal-reading risk until the instructor
  answers or the owner decides not to ask.
- Technical risk: nothing in the adopted design has been verified by running
  code. The M1 spikes need a model key and, for the cloud parts, a go-ahead
  with a cost; neither exists yet.
