# ADR 0100: The Second A2A Go or No-Go, After the Audits

- Captured at (UTC): 2026-12-01T08:00:30Z
- Status: accepted by the agent on the rule of ADR 0004; the owner may change it.
  A cut would be the owner's decision and is not proposed.
- Milestone: M7 (T-GATE-18).
- Source: ADR 0004 (the two points and the fallback); ADR 0038 (the first go);
  ADR 0099 (the audits and the corrections);
  [the owner's six decisions](../prompts/2026-11-26T085209Z-owner-approves-the-six-m7-decisions.md).
- Supersedes: ADR 0098
- Second go or no-go: go

## Context

ADR 0004 gates the fifth feature on two points: the M1 spike (ADR 0038) and the
M7 exit. ADR 0098 recorded a go on evidence that two audits then found incomplete
for six rows. The corrected code and checks were run again on one build.

## Decision

Go. Every other M7 row of the test plan has passing evidence on
`build-998f4b441e0c` (`planning/evidence/m7-final-index-20261201.md`):

| Row | Evidence |
| --- | --- |
| T-OBJ-08 | planning/evidence/m7-t-obj-08-8f1ec19a-20261201.json |
| T-OBJ-16 | planning/evidence/m7-t-obj-16-8f1ec19a-20261201.json |
| T-A2A-01 | planning/evidence/m7-live-report-5a0c2952-20261201.json |
| T-A2A-02 | planning/evidence/m7-t-a2a-02-static-8f1ec19a-20261201.json |
| T-A2A-03 | planning/evidence/m7-compose-8f1ec19a-20261201/T-A2A-03.json |
| T-A2A-04 | planning/evidence/m7-compose-8f1ec19a-20261201/T-A2A-04.json |
| T-A2A-05 | planning/evidence/m7-tck-5a0c2952-20261201/T-A2A-05.json |
| T-A2A-07 | planning/evidence/m7-compose-8f1ec19a-20261201/T-A2A-07.json |
| T-A2A-08 | planning/evidence/m7-compose-8f1ec19a-20261201/T-A2A-08.json |
| T-A2A-09 | planning/evidence/m7-compose-8f1ec19a-20261201/T-A2A-09.json |
| T-A2A-10 | planning/evidence/m7-compose-8f1ec19a-20261201/T-A2A-10.json |
| T-A2A-11 | planning/evidence/m7-t-a2a-11-static-8f1ec19a-20261201.json |
| T-A2A-11 | planning/evidence/m7-live-report-5a0c2952-20261201.json |
| T-A2A-12 | planning/evidence/m7-compose-8f1ec19a-20261201/T-A2A-12.json |
| T-A2A-13 | planning/evidence/m7-compose-8f1ec19a-20261201/T-A2A-13.json |
| T-A2A-14 | planning/evidence/m7-live-report-5a0c2952-20261201.json |
| T-A2A-15 | planning/evidence/m7-compose-8f1ec19a-20261201/T-A2A-15.json |
| T-A2A-16 | planning/evidence/m7-live-report-5a0c2952-20261201.json |
| T-SAFE-23 | planning/evidence/m7-compose-8f1ec19a-20261201/T-SAFE-23.json |
| T-ADV-05 | planning/evidence/m7-attacks-5a0c2952-20261201/index.json |
| T-ADV-06 | planning/evidence/m7-attacks-5a0c2952-20261201/index.json |
| T-GATE-17 | planning/evidence/m7-compose-8f1ec19a-20261201/T-GATE-17.json |

## Alternatives

- No-go: the fallback of ADR 0004. Not supported by the results above.
- Wait for M9's merged build: the point is fixed at the M7 exit.

## Consequences

- A2A stays on the claim list; M9 may seal the test-set specification with it.
- The claim is bounded: the live figures are one run each on seven development
  tasks; T-A2A-01 held in two of the three full live runs of M7, and in the one
  on this build; the test-kit run is supporting evidence, not full conformance.
- Grading risk: the sealed run may differ; the model reader can misread an
  invoice, and the dispute then fails as in the first run.
- Technical risk: the limits that ADR 0099 accepts; the timing on Cloud Run is
  T-A2A-17 at M10.
- The checks run again on the merged build at M9.
