# ADR 0120: Section 10 Resolved to Variant A at Sealing

- Captured at (UTC): 2026-12-05T19:18:14Z
- Status: accepted; agent decision under the owner's instruction to start M9,
  following ADR 0100 (the second A2A go) and the sealing procedure of the
  test-set specification (Sections 10 and 12.2).
- Milestone: M9 (checks T-GATE-52, T-GATE-18; M9 exit line 6).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  ADR 0008 item 4; ADR 0041; ADR 0100; test-set specification draft version 4,
  `planning/evidence/m2-test-set-specification-draft-v4-20261121.md`
  (SHA-256 `b41c70b595cb54e9289265e8b36e7f298d2380e1f8e1e60461f66e15e9dc2292`, pinned by the
  T-GATE-50 event `20261121T031415271508Z-change-e391844487`).

## Context

The M2 draft fixed every part of the test-set specification except Section 10,
the A2A-dependent part, which holds two variants: A, A2A kept, and B, the
fallback of ADR 0004. Section 10 says that at sealing one variant is kept and
the other deleted, the line "Variant in force" names the kept variant and its
decision record, a statement of the kept variant that the M7 design has made
untrue is corrected, and the diff is reproduced verbatim in the seal decision
record. ADR 0100 records the second A2A go or no-go at the M7 exit: go.

## Decision

1. Variant A is kept and Variant B (10.2, items B1 to B5) is deleted.
2. The line "Variant in force" now names Variant A and ADR 0100.
3. No statement of Variant A needs a correction. Each item was read against the
   build:
   - A1: one bearer token per vendor, compared by digest and held as a secret
     (ADR 0091 item 2; ADR 0092 item 5).
   - A2: every vendor of a generated world is cooperative or stubborn and the
     vendor-record vendors split about evenly; the sealing tool's check
     SECTION-10 verifies it on the sealed world.
   - A3: the stubborn persona's input-required condition is a rule in
     counterparty code (`counterparty.rules.stubborn_rule`), and the
     delivery-note question is answered by desk code from ledger facts
     (ADR 0091 items 4 and 6).
   - A4 and A6: counterparty code fills the data part of the vendor-evidence
     artifact from the vendor's records; the persona's model writes only the
     words (ADR 0091 item 5). The condition of A6 ("if the M7 design keeps the
     model as their author") does not hold, so A6 needs no revision and no
     owner decision under P27 or P28.
   - A5: the `vendor` schema carries no grant to `desk_rw` (`db/grants.sql`,
     generated), and counterparty answers only about the PO of the delivery
     that the asking case's invoice bills.
   - A7: the sealed world uses the build's standard Agent Cards.
   - A8: ABL-A2A runs with vendor contact disabled by test-only wiring, which
     M9 moved to the test tree and the evaluation image (ADR 0116).
   - A9: A2A turns per case is a metric of the M11 campaign.
4. The sealed specification is
   `planning/evidence/m9-test-set-specification-sealed-20261205.md`. Its diff
   from the M2 draft, made with three lines of context, follows verbatim. It
   touches only Section 10.

```diff
--- m2-test-set-specification-draft-v4-20261121.md
+++ m9-test-set-specification-sealed-20261205.md
@@ -1597,9 +1597,9 @@
 
 This is the only section that may change at sealing [T-GATE-52; MS M9.6].
 
-Variant in force: open until sealing. It is fixed by the decision record of
-the second A2A go or no-go at the M7 exit [ADR 0004 Cut order; MS M7.2;
-T-GATE-18].
+Variant in force: A, A2A kept (10.1). It is fixed by ADR 0100, the decision
+record of the second A2A go or no-go at the M7 exit, which records a go
+[ADR 0004 Cut order; MS M7.2; T-GATE-18].
 
 At sealing:
 
@@ -1666,31 +1666,6 @@
   - passes: 3;
   - not run on the sequences.
 - A9 Added metric: A2A turns per case [PLAN 7 Metrics].
-
-### 10.2 Variant B: A2A cut (the fallback of ADR 0004)
-
-- B1 Channel. Vendor evidence arrives through ledger fixtures and a plain
-  authenticated service [ADR 0004 Cut order, item 1]. The vendor-side records
-  are the same as in Variant A, delivered through the channel that the cut
-  decision record defines. The credential slot of 3.2 is the credential
-  that the cut decision record defines for that service, if any [P04].
-- B2 No personas, no Agent Cards and no A2A metric [ADR 0004 Cut order,
-  item 1; PLAN 4.5].
-- B3 No A2A ablation. The checks that cite only A2A rows are retired, never
-  deleted [TP r6; MILESTONES Summary].
-- B4 If the fallback delivers the records as ledger fixtures that the
-  rules-only baseline can read, the baseline's results on the 7
-  vendor-record tasks are reported with that note [PLAN 7 Comparisons; P20].
-  The desk never reads those fixtures directly (B5).
-- B5 Scope of records [P52]. The fallback answers only about the compared
-  PO of the asking case, which it takes from its records of the delivery
-  that the asking case's invoice bills, and the desk obtains vendor-side
-  records only through that answer: every table that holds vendor-side
-  records, ledger fixtures included, carries no grant to `desk_rw`, the
-  desk's database role that PLAN 5 names, and only the fallback service
-  reads it [P52]. It returns no record of another PO, so session 2 of an
-  S-POS sequence cannot obtain the factor from session 1's PO, and the
-  records of session 2's PO hold no conversion.
 
 ## 11. What may not change at sealing
 
```

5. `scripts/seal_gate.py` judges T-GATE-52 over the ledger, this record and the
   set: the seal event pins the sealed specification and states its digest and
   the set digest; the diff is recomputed and must touch only Section 10 and
   equal the block above; this record's decision event precedes the seal event.

## Alternatives

- Keep both variants with a note: Section 10 asks that one be deleted, and the
  sealed text would then not say which channel the campaign uses.
- Correct A3 to name the remittance-advice question of the stubborn persona
  (on a credit memo since ADR 0091 item 4, and on bank details since ADR 0125):
  A3 states the condition "for example", the question does not make A3 untrue,
  and gold depends on no vendor round, so a change would widen the diff without
  need.

## Consequences

- From the seal on, the sealed specification and the set are never edited
  (12.2 step 11); a later defect follows P28.
- Grading risk: low for T-GATE-52, whose pass condition the checker reads
  literally; the claim rests on Variant A, so a later cut of A2A would need a
  P28 decision and a new seal.
- Technical risk: the sealed run uses the live vendor personas; A3's
  delivery-note round and the off-template question depend on the M7 and M8
  code at the sealing commit, which the seal record names.
