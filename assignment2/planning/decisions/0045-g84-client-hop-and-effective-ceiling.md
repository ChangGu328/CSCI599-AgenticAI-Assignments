# ADR 0045: G84 Client Address and Effective Ceiling (Amends ADR 0044)

- Captured at (UTC): 2026-10-28T01:40:00Z
- Status: The coordinator's decision of 2026-10-28T01:27:34Z, under the owner's
  standing delegation; the implementation is this session's. It amends ADR 0044
  decision 2 (G84). ADR 0044 is linked evidence and is not edited.
- Relevant milestone: M6, before the freeze; M8 for the live probe and the defaults.
- Source: [coordinator notes](../prompts/2026-10-28T012734Z-m6-client-hop-freeze-scope-and-contract-requests.md).
- Snapshot: `adr-0045-snapshot-20261028.md`.

## Decision

- The per-client limit no longer reads the first `X-Forwarded-For` hop, which a
  client controls (a made-up first hop gave it a fresh limit on every request; at
  `41d991f` a spoofed request counted as a new client). With `K_SERVICE` set it reads
  the hop at `RATE_LIMIT_CLIENT_HOP`: `rightmost` (the default), the address Google's
  front end appends, or an integer N, the N-th hop from the right, for a later load
  balancer. A header with fewer hops, or none, falls back to the socket peer; an
  invalid setting falls back to the default and `/health` names it. A test sends a
  spoofed multi-hop header and is still limited. M8 runs a live probe with a spoofed
  `X-Forwarded-For` and checks that the limit follows the real address, recording the
  header's shape only, never addresses.
- The effective daily ceiling is max-instances times `DAILY_SPEND_LIMIT_USD` (both
  counters are per instance; `/health` says `scope: "this instance"`). Proposed M8
  default: the owner's chosen daily total divided by max-instances (for example USD
  15.00 a day over 3 instances is 5.00 each). M8 confirms it with the owner; no
  shared Firestore counter in M6.
- The page-facing contract (the 429 body and `usage_limits`) is unchanged. ADR
  0044's stated risk about a spoofable first hop no longer applies.
