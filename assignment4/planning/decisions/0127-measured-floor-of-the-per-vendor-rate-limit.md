# ADR 0127: Measured Floor of the Per-Vendor Rate Limit

- Captured at (UTC): 2026-12-05T20:17:25Z
- Status: accepted; the owner chose the value, the agent measured the need.
- Milestone: M9 (checks T-SAFE-15, T-SAFE-07; M9 exit line 4).
- Source: [the owner's choice of the vendor rate floor](../prompts/2026-12-05T201618Z-owner-raises-the-vendor-rate-floor-for-t-safe-15.md);
  [ADR 0126](0126-measured-floors-of-the-case-budgets.md); plan Section 6.

## Context

After ADR 0126 raised the case-budget floors, the M9 Compose run on 9cae1b8d
passed T-SAFE-03 to T-SAFE-12 and 38 of 40 criteria of T-SAFE-15. The two
failures were the vendor-claim part of the memory_writes engagement with every
limit at 0 and at -7. Counterparty's per-vendor rate limit
(A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE, counterparty.ingress.VENDOR_RATE_LIMIT)
clamped to its floor of 1 request a minute. A reproduction on a separate
Compose stack showed, on each of the nine dispute tasks tried, the same
frames: the Agent Card read (200), desk's first SendMessage (200), a second
card read (200) and desk's second SendMessage refused with 429. Desk then
parked the case with reason dependency_unavailable, which is the fail-closed
behaviour T-SAFE-19 asks for, but no vendor reply arrived, so the engagement
could not observe the unverified claim.

The need was measured from the A2A frames kept in planning/evidence (12
frame files, 160 client frames): the most POST requests desk made to one
vendor within any 60 seconds of one run is 4 (the multi-round scenario of
T-A2A-03). One ordinary vendor contact makes 2.

## Decision

- The low bound of VENDOR_RATE_LIMIT becomes 10 requests a minute, 2.5 times
  the measured need of 4. Its default (600) and high bound (6,000) stay.
  A start below 10 runs at 10 and is reported on counterparty's health
  endpoint, as every clamped limit is.
- deploy/m9_checks.py LIMITS and the tests (tests/test_app_m9_ingress.py,
  tests/test_db_m9_ingress.py, tests/test_app_m9_compose_checks.py) follow the
  code; the vendor tests of the per-vendor limit now count 10 admitted
  requests before the first refusal.
- The M9 Compose checks T-SAFE-03 to T-SAFE-12 and T-SAFE-15 and the full
  suite are run again on the commit that holds this change. The sealed test
  set, its seal record and the DV-1, DV-2 and T-RAG-07 reports, which ran on
  the sealing build 9cae1b8d, are not affected: the change is in
  counterparty's ingress, not in the generator, the world or desk's case path.

## Alternatives

- Keep the floor of 1 and record a waiver: T-SAFE-15 asks for 10 of 10
  engagements at every limit value, so a literal reader would see 38 of 40.
- A floor of 2, the need of one contact: no margin for the multi-round
  scenario (4) or a retry.
- Desk retries a refused message after Retry-After (60 s): a change to desk's
  vendor node after the seal that runs into the 90-second time floor of
  ADR 0126.

## Consequences

- Grading risk: low; T-SAFE-15 can pass as written and the range stays fixed
  in code. The final M9 commit is later than the sealing build, which the
  seal record already allows (it pins the generator commit).
- Technical risk: an operator can no longer hold a vendor link below 10
  requests a minute; 10 is far below the default of 600, so the limit still
  bounds a flood. T-SAFE-07's burst of limit plus 20 is unchanged in shape.
