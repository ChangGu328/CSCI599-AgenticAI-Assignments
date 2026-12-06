# ADR 0168: Three Service Defects from T-GATE-42, and the Third Release Candidate

- Captured at (UTC): 2026-12-06T11:54:19Z
- Status: accepted; agent decisions under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (checks T-GATE-36 to T-GATE-39 and T-GATE-42).
- Source: the full T-GATE-42 Compose run on the rc-1 images (14 of 174 cases
  failed, then the runner crashed in its teardown); the rerun of T-GATE-36 to
  T-GATE-39 on images built from rc-2 after the runner fixes below;
  [ADR 0166](0166-a-gemini-key-holds-a-dot-and-the-second-release-candidate.md).

## Context

Ten of the 14 failures, and the crash, were defects of the runner,
evals/release/gate42_compose.py:

- Its task pool took any development task, and under the double's script 33
  of 120 tasks park with evidence_gap even on a healthy stack. In-flight
  cases on those tasks could never finish (6 cases).
- Payment-run tasks ran short, because whether a task routes to a payment run
  depends on what the volume has already paid (2 cases).
- The double was left stopped after a model-refuse case, and revived before
  desk was recreated after a model-hang case (2 cases).
- The teardown revived a double it had just removed (the crash, after every
  phase had been written).

The other four failures are service defects. They failed the same way on rc-1
and rc-2 images:

- B1, T-GATE-37 desk/database/hang: GET /cases/{id} answered 503 after 12 s,
  over the 8 s limit. case_page awaited four reads one after another, each
  with its own 3 s connect timeout.
- B2, T-GATE-36 counterparty secret:A4_DB_PASSWORD absent and malformed: the
  a2a_link entry was degraded with "no database: ...", a reason that does not
  name secret:database.
- B3, T-GATE-36 counterparty secret:A4_VENDOR_TOKEN_FILE malformed: health
  reported ok. VendorTokens.from_env read the variable A4_VENDOR_TOKEN_FILE
  itself as the token of a vendor coded FILE, its value being the file's
  path. So a malformed file went unnoticed, and on a healthy stack a bearer
  equal to the path was accepted for /vendors/FILE/. desk already excluded
  that variable (src/desk/vendors/peer.py).

## Decision

1. The runner calibrates its task pool on a fresh healthy stack before any
   in-flight case: it keeps only the tasks that reach a pending request and
   finish. Payment-run tasks come first, with one retry on a fresh volume when
   a volume runs out. It restores the double after desk is recreated, and
   never revives a removed double. The calibration rule, its counts and every
   task left out are written into each phase file. The judges of
   deploy/drills.py and the pass conditions are unchanged.
2. B1: case_page reads its four panels together (asyncio.gather), so a hung
   database costs one connect timeout.
3. B2: when the password secret is broken and the link is degraded, the
   link's reason begins with "secret:database is <reason>".
4. B3: counterparty's token reader skips A4_VENDOR_TOKEN_FILE, as desk's
   does. With a malformed file, no vendor token is configured and the link
   says so. The path is no longer a bearer for any vendor.
5. These are src/ changes after the tag, so the release candidate moves to
   a4-m10-rc-3. It is deployed with --recreate-database after the owner's
   dress rehearsal on rc-2 ends. The T-GATE-42 Compose phases run again in
   full on images built from rc-3. The rc-2 deploy's T-GATE-41 comparison is
   superseded by rc-3's.

## Alternatives

- Fix the runner by loosening the judges: the rows' pass conditions would
  weaken.
- Ship rc-2 and record B1 to B3 as known failures: B3 is an authentication
  flaw on the vendor ingress, and T-GATE-36 and T-GATE-37 would fail.
- Stop the rehearsal now: its spend is already incurred, and T-GATE-54 asks for
  the deployed topology, which rc-2 is.

## Consequences

- Grading risk: low. Each failure has a cause read from the case records and a
  fix; the reruns on the final images decide T-GATE-36 to T-GATE-42.
- Technical risk: medium. A third deploy and a full Compose rerun take about
  two more hours. B3 closes a flaw a token-file path could have reached.
