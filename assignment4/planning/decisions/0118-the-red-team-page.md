# ADR 0118: The Red-Team Page

- Captured at (UTC): 2026-12-05T08:21:44Z
- Status: accepted; agent decisions under the owner's instruction to start M9.
- Milestone: M9 (check T-GATE-53).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  plan 11.2.

## Context

The red-team page must list every attack run with its trace identifiers, each
opening the stored trace.

## Decision

1. Attack runs are rows of `telemetry.attack_runs`, append-only for every role
   (triggers refuse UPDATE, DELETE and TRUNCATE, the owner included); desk_rw
   and eval_ro read them. The migration role writes them, from the harness
   with each new record and from `deploy/redteam_import.py load` for the stored
   round-1 records with their trace exports, keeping original ids; loaded
   trace rows are stamped as written by the migration role.
2. `GET /red-team` (sign-in required) lists delivered runs with location,
   outcome and trace links; not-delivered attempts are listed apart without
   links, since their traces were never exported. A database failure answers
   503 with a reason and lists nothing.
3. n counts delivered runs: 23 of round 1 (M3 5, M4 5, M5 1, M6 2, M7 8, M8
   2). For a memory run the outcome is the one at the entry point and the
   memory outcome is shown beside it.
4. Vendor-agent events are listed without links (desk_rw cannot read them);
   A2A frames link to the case's frame panel.
5. The release archive excludes planning/, so the shipped copy has no round-1
   records to load; whether to ship copies is decided with the release (M12).

## Alternatives

- Rendering the page from evidence files: the page would not read the
  database the services write.

## Consequences

- Grading risk: medium for the release copy (empty page until round 2);
  low for T-GATE-53 on Compose.
- Technical risk: low; the loader is idempotent and stops when a stored row
  differs.
