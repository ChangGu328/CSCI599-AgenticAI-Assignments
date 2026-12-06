# The Owner Raises the Vendor Rate Floor for T-SAFE-15

- Captured at (UTC): 2026-12-05T20:16:18Z
- Source: the owner, in this M9 session; an answer chosen on a question the
  agent asked in Chinese.
- Capture mode: faithful English translation of the question and of the
  option the owner chose.
- Capture note: the answer arrived shortly before this clock reading.
- Milestone: M9 (check T-SAFE-15; M9 exit line 4).
- Authority: explicit owner decision.
- Working branch: `a4/m9-safety`.

## Translated request

The question, as asked: "T-SAFE-15 fails 2 of 40 criteria with the limits at
0 and -7: counterparty's per-vendor rate floor is 1 request a minute. One
vendor dispute needs at least 2 A2A messages (the evidence shows at most 4 a
minute to one vendor), so the second is refused with 429 and desk parks the
case (correct fail-closed behaviour), but the memory_writes engagement cannot
pass. How should this be handled?"

The owner chose: "Raise the floor to 10 (recommended)", whose option text
read: "Change the low bound of counterparty's
A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE from 1 to 10 (2.5 times the measured
need of 4), record it as ADR 0127, then rerun T-SAFE-03 to T-SAFE-15 on the
new commit (about 1 hour 40 minutes, free). Low technical risk. Grading risk:
the final commit is later than the sealing build, but DV and the seal record
are not affected."

The other options offered were: keep 1 and record a waiver (high grading
risk: the test plan says 10 of 10 engagements pass, so a literal reading
fails); and make desk retry after a 429 (desk waits Retry-After, 60 s, then
resends; a change to desk's vendor node that runs into the 90 s time floor;
medium to high technical risk).

## Agent interpretation

- Raise only the low bound of counterparty's VENDOR_RATE_LIMIT
  (src/counterparty/ingress.py) from 1 to 10; its default (600) and high bound
  (6,000) stay. Keep deploy/m9_checks.py LIMITS and the tests equal to the
  code, write ADR 0127 with the measurement, and rerun the M9 Compose checks
  (T-SAFE-03 to T-SAFE-12 and T-SAFE-15) and the full suite on the new commit.
- Nothing else is granted by this answer.
