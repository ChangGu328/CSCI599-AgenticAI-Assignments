# A-7 Projection from the Ten-Case Token Pilot (WP-I, M3)

Draft for review; not evidence until the owner or the M3 session records it.
Check: T-GATE-51, A-7 part (plan Section 13, row A-7). Label: projection from
a single ten-case pilot run.

## The pilot (measured)

- Stack: local Docker Compose, project csci599-a4, images built from a clean
  export of commit 65090965ac9accf42b3933b1b16312b0c6b2e3c3, build id
  build-742ec68a12c2, fresh database; desk with `A4_CASE_WIRING=agent` and
  `A4_READER=model` (the production reader, real model reading).
- Tasks: the first ten development task ids in order, dev-001 to dev-010
  (rule fixed before the run). Run id `wpi-a7-pilot-agent-model`, started
  2026-11-25T09:23:49Z.
- Meter: `telemetry.model_calls` read as eval_ro (scripts/spend.py). 28 calls,
  all on the primary route claude-haiku-5-5 with outcome ok, no fallback:
  83,297 input and 20,136 output tokens, USD 0.0184 at list price.
- Per case (run totals over 10 tasks, because the intake reader's 10 calls run
  before the case row exists and carry only the run id): 2.80 calls, 8,329
  input and 2,013 output tokens, USD 0.00184. By node: intake reader 10 calls
  (USD 0.0082), planner draft 9 (USD 0.0030), clause reader 9 (USD 0.0072).
  dev-004 parked as unreadable_invoice after the reader, so it made no planner
  or clause-reader call. Strict success 7 of 10 (informative only).
- Rate: 28 calls between the first and last call, 1.54 minutes, 18.1 calls per
  minute; mean intake 10.0 s per case. The harness sends one case at a time, so
  this is the rate of a sequential harness, not provider capacity. Cross-check:
  the A-5 agent run of record made 68 calls in 3.38 minutes, 20.1 per minute.

## Assumptions

- Prices: claude-haiku-5-5 USD 0.10 input and 0.50 output per million tokens
  (src/desk/model_routes.json; thinking billed as output). No fallback traffic,
  no cache discount.
- Heavier M4+ agent: multiplier 2.5 on calls and tokens per case. Basis: about
  3.6 calls per case once revisions (19 of 120 development tasks), second
  retrieval rounds (26 of 120) and A2A turns (7 of 120) are added, about 1.3
  times today's count, and prompts about 2 times longer with the added
  context; 1.3 x 2 rounded to 2.5. Applying it to calls overstates the call
  count, which keeps the time estimate conservative. Break-even: the cap with
  30 percent headroom is reached at a multiplier of 4.1.
- Every count of cases is an assumption with its basis stated per item in
  a7-projection.json.

## Itemized projection (multiplier 2.5: 7.0 calls, 20,824 input and 5,034 output tokens per case)

| Item | Cases | USD (list) | In M11 campaign |
| --- | ---: | ---: | --- |
| M4 to M10 development runs (18 full runs of 120) | 2,160 | 9.93 | no |
| M8 development two-session sequences (3 x 30 x 2) | 180 | 0.83 | no |
| Development ablations M4 to M8 | 350 | 1.61 | no |
| M10 rehearsal, T-GATE-54 (120) | 120 | 0.55 | no |
| Beat rehearsals and recording (25 storyboard runs x 5) | 125 | 0.57 | no |
| Three sealed passes (3 x 120) | 360 | 1.66 | yes |
| Sealed two-session sequences (3 x 30 x 2) | 180 | 0.83 | yes |
| M11 ablations, 3 passes each | 780 | 3.59 | yes |
| Baseline, 3 passes (no model call) | 360 | 0.00 | yes |
| Attack round 1 and its M9 recheck | 34 | 0.16 | no |
| Attack round 2 | 33 | 0.15 | yes |
| Reruns after fixes (one sealed pass with sequences, one round 2) | 213 | 0.98 | yes |
| Total | 4,895 | 20.86 | |

- Total times 1.3: USD 27.12, against the cap of USD 45 (ADR 0006 item 5,
  ADR 0036 item 6): under the cap with 30 percent headroom. With the spend
  known before this projection (about USD 2.06: M1 about 1.62, M3 thin-agent
  development about 0.37 from a scratch log, WP-I 0.06), USD 29.18, still under.
- Upper bound: if every case with model calls used its whole per-case budget
  (200,000 tokens, `Budget` in src/desk/ports.py and `TOKEN_LIMIT` in
  src/desk/safety/tool_policy.py), the total would be USD 126.98, times 1.3
  USD 165.07, over the cap. The cap holds only while the M4+ agent stays under
  4.1 times today's per-case cost; the M4 and M5 development runs should
  measure it again.

## M11 campaign time

- Campaign items: the sealed passes, sealed sequences, M11 ablations,
  baseline, round 2 and reruns: 1,926 cases, 1,566 with model calls, 10,962
  model calls at 7.0 per case.
- At the measured 18.1 calls per minute: 604.5 minutes (about 10.1 hours).
  Sequentially at the measured 10.0 s per case times 2.5: 653.0 minutes
  (about 10.9 hours). Both within 2 days (2,880 minutes). Baseline passes make
  no model call and took about 0.1 s per case in the A-5 baseline run.
- Provider limits assumed: claude-haiku-5-5 on the Start tier, 4,000 requests,
  2,000,000 input tokens and 400,000 output tokens per minute
  (planning/evidence/m0-verified-facts-20261119.json, fact "d. Anthropic:
  Haiku 5.5 limits and package", verified). The measured rate is 0.45 percent
  of the request limit, about 54,000 input and 13,000 output tokens per
  minute; ADR 0039 item 4 records only a 20-requests-per-minute lower bound
  from the A-3 probe. The campaign is bounded by latency, not by the limits.

## Limits of this projection

- One pilot of ten cases, 1.5 minutes of calls, on Docker Compose; the
  campaign runs on the deployed topology, whose latency was not measured here.
- The M4+ multiplier and the case counts are assumptions, not measurements.
- Spend before WP-I is approximate and may omit M3 spend not in the scratch log.
