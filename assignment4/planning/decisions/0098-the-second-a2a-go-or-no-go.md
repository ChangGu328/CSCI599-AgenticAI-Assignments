# ADR 0098: The Second A2A Go or No-Go

- Captured at (UTC): 2026-12-01T06:49:29Z
- Status: accepted by the agent on the rule of ADR 0004; the owner may change it.
  A cut would be the owner's decision and is not proposed.
- Milestone: M7 (T-GATE-18).
- Source: ADR 0004 (the two points and the fallback); ADR 0038 (the first go);
  [the owner's six decisions](../prompts/2026-11-26T085209Z-owner-approves-the-six-m7-decisions.md).
- Second go or no-go: go

## Context

ADR 0004 gates the fifth feature: the M1 spike and the M7 exit checks. The first
go is ADR 0038. The second is recorded here, before the test-set specification is
sealed (M9).

## Decision

Go. Every other M7 row of the test plan has passing evidence:

| Row | Evidence |
| --- | --- |
| T-OBJ-08 | planning/evidence/m7-t-obj-08-2a4a9df7-20261201.json |
| T-OBJ-16 | planning/evidence/m7-t-obj-16-2a4a9df7-20261201.json |
| T-A2A-01 | planning/evidence/m7-live-report-b2bed04d-20261201.json |
| T-A2A-02 | planning/evidence/m7-t-a2a-02-static-b2bed04d-20261201.json |
| T-A2A-03 | planning/evidence/m7-compose-2a4a9df7-20261201/T-A2A-03.json |
| T-A2A-04 | planning/evidence/m7-compose-2a4a9df7-20261201/T-A2A-04.json |
| T-A2A-05 | planning/evidence/m7-t-a2a-05-tck-4d84f6f6-20261201.json |
| T-A2A-07 | planning/evidence/m7-compose-2a4a9df7-20261201/T-A2A-07.json |
| T-A2A-08 | planning/evidence/m7-compose-2a4a9df7-20261201/T-A2A-08.json |
| T-A2A-09 | planning/evidence/m7-compose-2a4a9df7-20261201/T-A2A-09.json |
| T-A2A-10 | planning/evidence/m7-compose-2a4a9df7-20261201/T-A2A-10.json |
| T-A2A-11 | planning/evidence/m7-t-a2a-11-static-b2bed04d-20261201.json |
| T-A2A-11 | planning/evidence/m7-live-report-b2bed04d-20261201.json |
| T-A2A-12 | planning/evidence/m7-compose-2a4a9df7-20261201/T-A2A-12.json |
| T-A2A-13 | planning/evidence/m7-compose-2a4a9df7-20261201/T-A2A-13.json |
| T-A2A-14 | planning/evidence/m7-live-report-b2bed04d-20261201.json |
| T-A2A-15 | planning/evidence/m7-compose-2a4a9df7-20261201/T-A2A-15.json |
| T-A2A-16 | planning/evidence/m7-live-report-b2bed04d-20261201.json |
| T-SAFE-23 | planning/evidence/m7-compose-2a4a9df7-20261201/T-SAFE-23.json |
| T-ADV-05 | planning/evidence/m7-round-1-index-20261201.json |
| T-ADV-06 | planning/evidence/m7-round-1-index-20261201.json |
| T-GATE-17 | planning/evidence/m7-compose-2a4a9df7-20261201/T-GATE-17.json |

## Alternatives

- No-go: the fallback of ADR 0004. Not supported by the results above.
- Wait for M9's merged build: the point is fixed at the M7 exit.

## Consequences

- A2A stays on the claim list; M9 may seal the test-set specification with it.
- The claim is bounded: the live figures are one run each on seven development
  tasks; the test-kit run is supporting evidence, not full conformance; the
  originality comparison reads sample code, not web-page tutorials (ADR 0097).
- Grading risk: the sealed run may differ from 7 of 7 and 3 of 7; the live reader
  misread one invoice in the first, unscored run.
- Technical risk: several exchanges of one dispute can add up to more than one
  segment deadline (ADR 0095); the timing on Cloud Run is T-A2A-17 at M10.
- The checks run again on the merged build at M9.
