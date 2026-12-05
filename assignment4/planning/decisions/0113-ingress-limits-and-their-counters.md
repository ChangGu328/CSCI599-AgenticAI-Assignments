# ADR 0113: Ingress Limits and Their Counters

- Captured at (UTC): 2026-12-05T08:21:44Z
- Status: accepted; agent decisions under the owner's instruction to start M9.
- Milestone: M9 (check T-SAFE-07).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  plan Section 6, ingress; ADR 0014.

## Context

Sign-in, service identities and vendor tokens existed; request size limits and
per-user and per-vendor rate limits with counters in PostgreSQL did not.

## Decision

1. Counters live in two append-only telemetry tables:
   `telemetry.ingress_requests` for desk and gate (vendor_rw has no grant) and
   `telemetry.vendor_ingress_requests` for counterparty. Admission takes a
   two-key transaction-level advisory lock, counts the admitted rows of the key
   and of the inserting role in a sliding 60-second window and inserts the
   request's row in the same statement. The payload column is unused and kept
   like every telemetry table's.
2. Counterparty refusals are rows (`too_large`, `rate_limited`) of its own
   table and frame-capture rows, since the trace schema has no counterparty
   service; desk and gate write a guardrail event for 413, 429 and 503. A 401 or
   403 writes none, which keeps T-GATE-40 ("a request without a session writes
   nothing").
3. Rate limiting runs as middleware before the per-route anti-forgery check, so
   a forged POST from a signed-in browser uses that user's quota. Login and
   logout are not counted.
4. An oversized form answers 413 (`BodyTooLargeError`) instead of being read as
   empty and refused with 403; bodies are buffered up to the limit, intake's up
   to its own larger limit.
5. Defaults: 600 requests per minute per user and per vendor (range 1 to
   6,000), raised from 120 after the M4 continuation test, which sends about 114
   intakes from one clerk within a minute, was refused. A missing or failing
   counter store answers 503 while health answers 200, degraded.

## Alternatives

- In-memory counters: lost on restart and wrong with more than one instance.
- Counting refusals of 401/403 as guardrail events: breaks T-GATE-40.

## Consequences

- Grading risk: low to medium. A demonstration of a 429 sets a lower limit; the
  counterparty edge records refusals as rows rather than guardrail events.
- Technical risk: counter rows are never pruned (no retention job); /login has
  no per-username limit.
