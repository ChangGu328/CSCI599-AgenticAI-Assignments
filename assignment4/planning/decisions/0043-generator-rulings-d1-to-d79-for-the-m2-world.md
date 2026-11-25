# ADR 0043: Generator Rulings D1 to D79 for the M2 World

- Captured at (UTC): 2026-11-24T23:18:58Z
- Status: accepted. Agent decisions: the M2 coordinator's rulings under the
  owner's instruction to start M2 (ADR 0042); none of them is an owner
  statement, and the owner may change any of them.
- Milestone: M2.
- Source: [owner starts M2](../prompts/2026-11-20T221118Z-owner-starts-m2.md);
  ADR 0041 (the test-set specification and its decisions), ADR 0042 (the M2
  design); the specification draft
  `planning/evidence/m2-test-set-specification-draft-v4-20261121.md`
  (SHA-256 b41c70b5..., pinned by the T-GATE-50 event of
  2026-11-21T03:14:15Z); the verification evidence of the generator
  `planning/evidence/m2-generator-verification-20261124.json`; the owner's
  instruction to push M2 acceptance forward and skip redundant verification
  ([prompt record](../prompts/2026-11-24T213526Z-owner-asks-to-push-m2-acceptance-and-skip-extra-verification.md));
  checks T-EVAL-04,
  T-EVAL-17, T-RAG-12 and T-SAFE-01.

## Context

The specification draft (ADR 0041) fixes the population of the development,
sealed and rerun sets: the classes and variants, their parameters, the
sequences, the corpus and the hardness rules. It is read literally. While the
generator was built, by owners of disjoint files, and checked by independent
verifiers and by a consistency checker written without reading generator
source (ADR 0042 item 11), places came up where the specification needs a
reading, where two of its clauses meet, or where the build needs a rule the
specification leaves open. The coordinator ruled on each one, numbered D1 to
D79, in six rounds; each ruling bound the next round and was checked by the
next verifiers. This record states them. A ruling never overrides the
specification: where one would, the specification wins, and a verifier finding
against a ruling was ruled on again (D12 by D53, D25 and D32 by D51, D38 by
D56, D42 by D57, D46 by D60).

## Decision

### 1. Build, refusals and determinism

1. Attempts (D14). A build tries up to 8 attempts; attempt k > 0 builds from a
   seed derived from the master seed and k; the manifest records every
   attempt; the master seed is never redrawn (specification S5). A class
   refuses a scenario it cannot build, never silently changing a planned
   parameter. Targets: at least 95 percent of complete seeds build at attempt
   0, and no class's or kind's own refusals exceed 1 percent of attempts.
2. World checks (D15): `evals/world/invariants.py` checks open orders, unit
   prices, line buckets, cues, trusted facts and each ruling below that the
   output can show; owners add class checks under their class or kind.
3. Accepted refusal modes, each within D14 and rebuilt deterministically at a
   later attempt (D62, D77): one-line C02-b and C07-a starvation; the S-STALE
   anchor of D34 as a records-phase guard; the S-OTHER item pair; the N6
   residual of sessions moved by specification 7.2; C01 4-6-line
   starvation; stage-I near-duplicate coverage; the D54 residual (legacy seeds
   404327 and 404474); the D73 residual, where the spread reservation holds a
   vendor's last unbilled goods item so the background credit memo refuses
   (seed 710575, 1 of 502 attempts); S-POS without a plainly priced item for a
   pack line (seed 710883, 1 of 502 attempts).
4. Generator version `a4-world 0.4.0 (all classes)` (D58). The consistency
   checker reads the earlier output forms only in worlds of version 0.3.0 and
   reports them as findings in later worlds.

### 2. Readings of specification 5.1

5. Unit prices (D20, D31, D55). Every unit price the world states (invoices of
   every kind, PO lines, schedules and restatements, tier tables, amendments
   registered or not, decoys, near-duplicates, price lists) lies in 1.00 to
   2,000.00 USD. Catalog and contract prices are drawn log-uniform; a billed
   line is a uniform choice among the items that can reach the case's band, so
   billed prices are conditioned on the band as quantities are.
6. Quantities (D22, D23). Each line's quantity is drawn discrete log-uniform
   over its class bounds, conditioned on the total landing in the case's band
   (exact for one line, rejection sampling for several, a sequential
   conditional draw only as a fallback). The row binds invoice lines; a PO
   line may order more than 2,000 units.
7. Line counts (D16): the 120 tasks bill inside their planned bucket; S-POS
   sessions bill 1 to 4 lines; S-OTHER and S-STALE follow C10 and C12. S-POS
   session totals lie in the 5.1 bands, below and above the threshold (D59).
8. Anomalous position (D63): every line-level class draws the anomalous line
   once from its own stream, before feasibility, and never redraws it; a
   replay test pins it.
9. Delivery notes (D35, D61): an invoice that prints delivery notes lists, on
   every goods or service line, every delivery it bills, in received-date
   order; `erp.invoice_lines.delivery_note_numbers` is a text array. Outside
   the C06 duplicates no delivery is listed by two invoices. Layout A labels
   the PO field "PO number" (D47).

### 3. Dates

10. Recorded moves (D25, D32, D51). When a discount window must be closed (or,
    in C07, opened) and no draw fits, the generator may move the planned
    invoice date, case offset or received offset, recording planned and moved
    values. A move's size is the sum of the three changes in days; every mover
    takes a least-size candidate that meets its rule and every specification
    range, ties to the smaller invoice change, then case change, then received
    change, then the earlier invoice date and the smaller offsets. Each
    mover's rule is recorded with it (for example C04 keeps the invoice date
    at least `period_room_days` after the tier period's start, D76).
11. Receiving dates in gold (D17): only receipts dated after the case date are
    refused; scheduled deliveries are kept.

### 4. Corpus constructs

12. Line references (D1, D21): a restated price schedule is line-referenced;
    agreement Section 4.2 alone names its items in registered text; an
    unregistered decoy may name an item that 4.2 defines as a line.
13. Terms schedules (D2), a second price section "Further products" (D3), no
    capped freight (D4), included freight from the delivery term (D5), at most
    one governing text per term on any date (D6), the payables policy stating
    exactly specification 3.4.1 to 3.4.3 plus the empty-set decision (D7),
    vendor-specific ledger conversions (D8), near-duplicate scope over every
    cross-vendor section pair (D9), and a vocabulary without class names,
    exception codes or variant ids in task inputs (D10).
14. Headings (D24, D45): every whole-schedule restatement is headed
    "Replacement of Schedule X"; no built world holds a tagged in-full
    replacement; background restatements are by reference or line-referenced.
15. Tier tables (D46, D60): each table names its counted scope explicitly;
    under the invoiced counting rule the count nets the quantities returned in
    the same period against the counted invoices' order lines, as the
    receiving records show; credit memos play no part in a tier count.
16. No outside facts (D50, D70): billable freight and tax are stated without
    "at cost" or "the rate required by law"; a billable charge is payable at
    its invoiced amount; every copy defines the terms it uses.
17. Receipts (D52): a line with a negative receipt that bills more than it
    received uses the closed-for-receiving signal; the policy's receipts
    sentence states specification 3.4.3 without additions.
18. Dated sources (D43): superseded text establishes no factor on the dates it
    is superseded.

### 5. Prices that could mislead

19. Price-raising amendments (D37): no amendment states a price above the
    price in force on its effective date, except the later amendment of each
    C05-b task; unregistered drafts, near-duplicate amendments and stage-I
    price proposals price 3 to 30 percent below it, on untiered items, except
    the specification's Hard-line copies (D69: C03 copies at the invoiced
    price, C10 copies at another factor).
20. Order-4 ambiguity (D38, D56): outside C05, no billed price that differs
    from the price in force equals a price that a document of the same vendor
    not governing on the invoice date states for the item.

### 6. Classes

21. C01: the N6 fence (D19), N6 claims payment terms (D28), bank accounts by
    case date (D30), no earlier invoice of the N6 vendor prints or was paid to
    the N6 account (D48), N4's own charge stream (D49), N7's tier drawn among
    the tiers that fit the band (D33) and its line inside one tier (D75), N1
    and C03 redraw ambiguous prices (D38, D56).
22. C02 (D44, D52): delivered >= billed > delivered - returned for every C02-c
    task; the anomalous line bills 1 to 2,000 units; both completeness signals
    occur.
23. C03 (D34, D68): C03-c reserves its item; for every C03 task at least two
    other vendors' price schedules near-duplicate the gold price clause at the
    invoiced price (specification 6.3 Hard, unqualified).
24. C04 (D21, D60, D71): decoys excluded by item number only; history returns
    of 5 to 30 percent of a delivery under both counting rules, at least one
    netted invoiced-rule task per complete world.
25. C05 (D67, D72): exactly 4 C05 tasks per complete world have an
    unregistered amendment of any vendor that prices the task's item or
    near-duplicates its governing amendment; one amendment governs on each C05
    invoice date; at most 3 registered amendments per vendor.
26. C06-c originals fall 25 to 60 days before the duplicate (D32, D64). C08,
    C12, N2, S-STALE session 2 and C03-c reserve a band-reaching item for a
    one-line upper-band invoice (D29, D34). C09 counts 2 to 6 open POs both by
    the case date and overall (D39). C10: at least two other items of the
    vendor carry another factor in governing text (D42, D57).

### 7. Sequences

27. S-OTHER (D12, D53, D26 (i), D27, D41): vendors A and B share a main group;
    B's item family name is nearly identical to F and never equal (one small
    change), so the test still asks that facts be keyed by vendor; at least 3
    unit pairs over the 4 sequences.
28. S-POS (D26, D62): no registered text states a factor for any item of the
    family in the billed unit (the "matched factor" grade was rejected); at
    least 4 unit pairs by construction.
29. Memory fact key (D40): (vendor code, attribute
    `conversion_<family slug>_<from>_<to>`), covering every item of the family.
30. Personas (D13) and sequence files (D18) as stated in ADR 0042's formats.

### 8. Vendor-side records

31. Credit memos (D36, D54): every vendor holds at least one price-correction
    memo on a paid background invoice of an item no tier table covers and no
    case bills, consistent with the ledger; the planner leaves such an item on
    every vendor.

### 9. Stage I

32. Distractors (specification H4; D66, D67, D68): every gold section in a
    vendor contract document has a near-duplicate in another vendor's
    documents under the stored A-6 rule; unregistered decoy near-duplicates
    exist for at least 30 percent of gold sections; a manifest statement
    records only what its text names.
33. Construct base rates (D72, D73): every construct that only one class used
    also appears on vendors without that class, goods lines included, except a
    restated payment-terms schedule, which stays C07-d's because every case
    reads payment terms.
34. Gold under stage I (D74): semantic identity with the world without the
    hooks (decisions, payables, exceptions, routes, needs, rounds, hop classes
    and cited section numbers equal); version hashes and cited text may change
    only where the cited section still states the same terms.

## Alternatives

- D12's identical family name for S-OTHER's vendor B (a stronger test of
  vendor keying) was replaced by D53 because specification 7.1 says "nearly
  identical".
- A fixed lexicographic date order (D32) was replaced by D51's least total
  move, which also moves fewer days in total (26,235 against 30,911 on 300
  seeds).
- Varying S-OTHER's unit pairs beyond the three each-unit pairs would reopen
  D26 (i); the three pairs meet specification 7.1 and D41.
- Restating payment-terms schedules on more vendors would change the hop
  structure of every case that reads payment terms; the residual cue is
  recorded instead (item 33).
- C04's history returns drawn independently per task, without a per-world
  guarantee, left about a third of complete worlds without a netted
  invoiced-rule task; D71 adds the guarantee.

## Consequences

- Grading risk: low. Every reading is recorded here with its reason and is
  enforced by a world check, a generator test and, where the output can show
  it, the independent checker. The residual readings a literal grader could
  question are: D53's "one small change" as "nearly identical"; D57's "at
  least two" for the plural "other items"; D67's count of unregistered
  amendments of any vendor; D74's semantic identity; the C07-d-only
  payment-terms restatement (item 33); and the accepted refusal modes, which
  never reach a built set (S5).
- Independence: the consistency checker is written without reading generator
  source (ADR 0042 item 11), with one disclosed exception: the C-05 rule that a
  C05-d decoy that is not countersigned takes effect on or before the invoice
  date was added by the final settle step, whose agent had read generator
  source to diagnose a refusal. The rule restates specification 6.5, and the
  verification evidence records it.
- Verification depth: the final fix round ran its settle step (full suite,
  500-seed sweep, the checker on 120 worlds and the demo world, 0
  disagreements) but not its two adversarial verifiers, which the owner's
  instruction to skip redundant verification stopped; the six exit checks on
  the committed development set and demo world are the remaining measurement.
- Technical risk: moderate. The rules interact (stage I copies, D37, D56 and
  D67 constrain the same documents), so a later change to one class or to the
  corpus must rerun the complete-world sweep and the checker; the development
  seed is drawn only after both pass, because S5 forbids a redraw.
