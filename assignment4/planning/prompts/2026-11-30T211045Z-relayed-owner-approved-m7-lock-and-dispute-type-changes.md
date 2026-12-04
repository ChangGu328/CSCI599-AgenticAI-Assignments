# Relayed: Owner-Approved M7 Lock Change and OpenVendorDispute Change

- Captured at (UTC): 2026-11-30T21:10:45Z
- Source: the coordinating session, relaying two changes it reports as
  owner-approved; the owner's own words were not given to this session.
- Capture mode: summary of the relayed message; not verbatim owner words.
- Capture note: the message reached this session on 2026-11-26, shortly after
  its clock reading 2026-11-26T09:11:17Z; the exact arrival time was not
  captured. The record was not written then; it is late, written at the clock
  reading above after the session was restarted.
- Milestone: M8 (merge steps); M7 (both changes).
- Authority: relayed owner approval; the M7 session holds the primary record.
- Working branch: `a4/m8-memory`.

## Translated request

As relayed: the branch a4/m7-lock moves a2a-sdk into the runtime dependencies
and merges to main before the feature branches; after it merges, M8 merges
origin/main, syncs its environment to the new lock and reruns every check
before its pull request, and makes no lock change of its own without asking
the owner. M7 removes the field vendor_id from the step kind
OpenVendorDispute (T-A2A-11); whichever of M7 and M8 merges second regenerates
the two fixed schema files with the generator and reruns T-GATE-12, never by
hand.

## Agent interpretation

- M8 makes no lock change. On 2026-11-30 a4/m7-lock holds no commit beyond
  main (200205ff), so the lock merge has not happened.
- No M8 code reads the vendor_id of a dispute step.

Not granted: any push, pull request, merge, paid call or cloud action.
