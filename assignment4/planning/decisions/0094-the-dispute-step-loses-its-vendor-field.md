# ADR 0094: The Dispute Step Loses Its Vendor Field

- Captured at (UTC): 2026-11-30T21:58:11Z
- Status: accepted. The owner's decision (prompt record 2026-11-26T08:52:09Z,
  decision 2); the wording is the agent's.
- Milestone: M7 (check T-A2A-11); affects M4 and M9.
- Source: [owner's decision](../prompts/2026-11-26T085209Z-owner-approves-the-six-m7-decisions.md);
  ADR 0017, item 5a; checks T-A2A-11 and T-GATE-12; plan Section 11.3.

## Context

The M3 shared type `OpenVendorDispute` carried `vendor_id` and `topic`. Check
T-A2A-11 asks that "the contact step has no vendor or address field". The M7
contact already took the vendor from the case and ignored the field.

## Decision

1. `OpenVendorDispute` keeps `kind` and `topic` only. The vendor of a dispute is
   the vendor of the case, whose code desk reads from `erp.vendors` and checks
   against its allowlist.
2. The fixed schema files are regenerated with `scripts/fixed_schemas.py`
   (check T-GATE-12). M8's separate, approved field `memory_refs` on `PlanStep`
   regenerates the same two files: whichever branch merges second regenerates
   them after merging `origin/main` and reruns T-GATE-12, and never merges the
   generated files by hand.
3. M4's reviser builds the step without the field; its session was told.

## Alternatives

- Keep the field and read the check as "no field that a model fills": rejected,
  because the check names any vendor field and clauses are read literally.

## Consequences

- Grading risk: lowers the risk that T-A2A-11 fails on its wording.
- Technical risk: low. Code that still builds the step with `vendor_id` fails
  validation, because the closed types forbid extra fields.
