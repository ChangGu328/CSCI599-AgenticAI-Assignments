# Owner Decisions: Quick Delivery; Freeze M6 After the Major Page Fix; Deploy Right After the M7 Merge

- Captured at (UTC): the instruction at 2026-10-28T04:53:11.023Z and the answers at
  2026-10-28T04:54:42.408Z, both in the coordinating session.
- Source: the project owner, writing directly in the coordinating session.
- Capture mode: the owner wrote the instruction and chose the options in Chinese.
  This is a reviewed English rendering.
- Relevant milestones: M6 (the freeze point), the follow-up page fixes, M7 and M8.

## Instruction (04:53:11Z)

Coordinator's translation: "Prioritize quick delivery."

## Question 1: when to freeze M6

The question said:
- The page-fix session is fixing the major table-rendering regression and 3 tests.
- The review also reported about 7 minor, experience-level issues. Examples: a 409
  when asking right after a reload, a duplicated tab sharing one session, wrong
  notice wording, and a button overflowing at 360 px.
- The question asked whether M6 should freeze once the major issue is fixed, with the
  minor issues fixed after the freeze.

Selected: "Freeze first, fix the minor issues later". The option said:
- M6 freezes once the table fix and the test fixes are in, about 30 to 40 minutes
  sooner.
- The minor issues are fixed after that, with regression tests, before the M8
  freeze. The sealed live held-out suite B is the final acceptance.
- Stated risk: M6's local held-out result applies to the build before these minor
  fixes, and the records say so plainly.

Not selected: "Fix everything, then freeze".

## Question 2: deploy early?

The question said:
- At the current pace, deployment can only happen after both M6 and M7 merge, at
  about 07:30 to 08:30Z.
- That is later than the 06:59Z due time, so there would be no live URL at the due
  time.
- The question asked whether to deploy a preview version before the M6 and M7
  merges. That would reverse D12, which the owner had rejected earlier.

Selected: "Keep the order; deploy as soon as M7 merges". The option said:
- There is no early deploy, but everything that can be done first is done first:
  the M8 scripts are written, and the owner fills in the keys in Secret Manager
  ahead of time.
- Then the deploy and the live verification can run as soon as M7 merges.
- Stated risk: there will most likely be no URL at the due time. If the work is
  submitted on time, the deployment criterion (15 points) is affected.

Not selected: "Deploy a preview version early". D12 stands.

## Why this record is outside the repository

The coordinator does not commit. The M6 work unit commits this record unchanged,
because question 1 sets its freeze point. The M8 work unit commits an identical
copy at the same path.
