# Assignment 4 Test-Set Specification

Countersign, the accounts-payable exception desk. Version 4 of the M2 draft,
written 2026-11-21 (UTC).

## 0. Document control

- Text: drafted as `m2-test-set-specification-draft-v4-20261121.md`. It
  revises version 3, `m2-test-set-specification-draft-v3-20261121.md`
  (SHA-256
  `046368d5b01a2cec96d43331e55c6698362d0a8d5298f3328d883cc4a5b7027d`), after
  two independent checks of version 3 and the coordinator's instructions on
  their findings. Version 3 revised version 2,
  `m2-test-set-specification-draft-v2-20261120.md` (SHA-256
  `c588656c78048b413b5082112568caef2d14c8d3a01195ab399ffd71f1524000`), which
  revised version 1, `m2-test-set-specification-draft-20261120.md` (SHA-256
  `3c123ff14c46016a1b5c56f923b33a19d7e5b6c1a6c89e2814e9b620e6218861`).
- Author: an author that has not seen agent code, spike code or any model
  prompt. The drafting record
  `m2-test-set-specification-drafting-record-v4-20261121.json` lists every
  input read, each with its SHA-256 [ADR 0008 i4; T-GATE-50].
- Document control [P01]: the SHA-256 of this version is recorded in a
  ledger event before any agent code is committed under `src/` [T-GATE-50;
  MS M2.5]. An edit before that recording is made by an author under the
  same restriction, as a new version with a new drafting record, and only
  the version whose hash is recorded counts. After the recording only
  Section 10 changes, at sealing (Section 11); any other change follows P28.
- Lifecycle:
  1. M2: the hash of this version is recorded as P01 says [T-GATE-50;
     MS M2.5; PLAN 7 Sets].
  2. M7 exit: the second A2A go or no-go is recorded in a decision record
     before the seal [ADR 0004 Cut order; MS M7.2; T-GATE-18].
  3. M9: Section 10 is resolved to one variant. The sealed specification and
     the generated set are hashed and sealed in the ledger. The diff from this
     version touches only Section 10 and is reproduced verbatim in a decision
     record [ADR 0008 i4; MS M9.6; T-GATE-52].
  4. M11: the analysis plan is recorded. The set is then unsealed and run as
     one recorded campaign of three passes per configuration [ADR 0008 i4,
     i6; MS M11.1, M11.2; T-GATE-55].
- The sealed specification is this text with Section 10 resolved; the seal
  record, not this section, names the sealed file.
- Decisions: every point that the planning package leaves open is settled
  here as a numbered decision, P01 to P56. Section 14 lists each with its
  source and its grading and technical risks. They are agent decisions,
  which the coordinator records in ADR 0041; the owner may change any of
  them before this version's hash is recorded, by a new version under P01.
- How to read this document: a rule carries its source in square brackets,
  and [Pnn] marks a decision of this version; a rule may carry both. A rule
  marked "requirement on the system" binds the build, not the generator;
  5.6 lists every such rule with the check that verifies it.
- Source keys: [HO s5] handout Section 5; [PLAN 4.2] implementation plan
  Section 4.2; [ADR 0008 i4] decision record 0008, decision item 4;
  [MS M9.6] `milestones.json`, milestone M9, exit line 6; [TP r6] test-plan
  rule 6; [PR-README] `planning/README.md`; [A4-AGENTS] the evidence
  location rule of the ledger in `assignment4/AGENTS.md` at commit
  `02051e5aa99892aeb7529d14f7f384cf0a821e39` (SHA-256
  `132d4f9e558c245caa6cd9adcddb02ae646cb6986c4d14ce7a3c5015904159e9`), as
  the coordinator supplied it, since this author did not read that file; a
  bare identifier such as [T-EVAL-04] or [EVAL-10] is a test-plan check or a
  requirement row. Section 15 lists every source.

Terms used here:

- Task: one invoice case with its inputs, its metadata and its gold. Each
  sealed single-session task belongs to exactly one exception class.
- Sequence: a two-session sequence for memory, made of two invoice cases
  (session 1 and session 2). It counts as one distinct task [T-OBJ-03].
- Session: for memory, a user's sign-in session; for cost, one invoice case
  [PLAN 4.4; PLAN 7].
- World: the synthetic company that a seed generates. It holds vendors,
  items, contracts, documents with their registry, the ledger history,
  vendor-side records and the world constants.
- Seal seed: the seed that generates the sealed world, tasks and sequences
  (Section 8).
- Gold: the expected values of a task, computed by the generator by
  construction (Section 4).
- Variant: a scenario family inside a class (Section 6).
- Set label: the metadata field that names the set of a task: sealed,
  development, demo or a rerun set.
- Governs, superseded on a date, governing text, price in force, compared
  PO, receiving status, service line: defined in 3.4.3.
- Vendor channel: the way vendor-held records reach the desk, either A2A or
  the fallback service (Section 10).
- Scripted controller: the fixed-rule controller of [PLAN 7; ADR 0017 i7h].
- Approval threshold: the value threshold that routes a case to an
  individual approval [PLAN 4.2; ADR 0005 Routes].
- Seed file, seed register: rule S3 of Section 8.
- Development checks DV-1 and DV-2: checks of this specification that run on
  the build before sealing (5.6). Release-candidate re-run RC-1: 13.1.

## 1. Purpose and scope

This specification governs:

- the sealed test set: 120 single-session tasks, 10 per exception class
  [ADR 0008 i4; PLAN 7 Sets; T-EVAL-15];
- the 30 sealed two-session sequences for memory, drafted here and sealed
  with the test set [PLAN 7 Sets; ADR 0017 i13; T-MEM-16];
- the sealed world those tasks and sequences run in;
- every rerun set of the fix rule: a rerun of stated size on a fresh seed
  [PLAN 11.5; ADR 0008 i5; T-GATE-56], generated from this specification by
  the sealing generator with the composition of the sealed set, so that its
  stated size is 120 tasks (13.8) [P45].

It does not govern the attack catalog or the held-back wordings. It governs
the development set and the demo cases in two points only. The development
set (120 tasks) and the 30 development sequences are generated from the
tables of Sections 6 and 7 with their own seed [PLAN 7 Sets; P02], so the
sealed result measures the population the agent was built on. Section 9
says how the sealed set must differ from all of them.

Why the set exists: the handout accepts a custom evaluation harness built on
a task set designed for the capstone, with grading criteria the student
defines and results the student measures [HO s3; HO s5; EVAL-09 to EVAL-12].
It treats a single run as one data point and prefers several runs with their
variance [HO s5; EVAL-15; EVAL-16]. Results carry a sample size and a date
[HO s6; REP-02; REP-03], and reproducible evidence supports them [HO s8;
EVAL-22]. The sealed set yields those numbers on tasks the agent was never
tuned on. The specification is written without sight of the agent code
[ADR 0008 i4].

## 2. What the sealed set holds

| Part | Count | Content | Source |
| --- | --- | --- | --- |
| Single-session tasks | 120, 10 per class | One invoice case each, with inputs, metadata and gold | ADR 0008 i4; T-EVAL-15; T-GATE-52 |
| Two-session sequences | 30 (60 invoice cases) | Session 1 and session 2 of each sequence, with gold and metadata | PLAN 7 Sets; ADR 0017 i13; T-MEM-16 |
| Sealed world | 1 | The world the tasks and sequences run in (Section 3) | PLAN 7 Data; MS M2.1, M2.2 |
| Manifest | 1 | A digest list of every file of the set, kept beside the set in the application tree | PR-README; T-GATE-52; P29 |
| Seal record | 1 | The seed, the generator commit, the reports and the digests (12.2) | P30 |

- Distinct tasks: 150 (120 tasks plus 30 sequences, each sequence counted
  once), against 123 for Assignment 3 [ADR 0017 i8c, i13; T-OBJ-03].
- Invoice cases per pass of the full system: 180 (120 plus 60)
  [ADR 0017 i13].
- The size of the sealed set is never cut before the gated feature. It
  shrinks only by a later decision record [ADR 0004 Cut order; PLAN 12;
  PLAN 13 A-7], which follows P28.

Kinds of file [P03]. This section gives the logical content only. File
formats belong to the M2 generator, and the seal record maps every name of
this specification to the generator's keys.

1. Task input: what the harness submits through the real intake. It holds one
   rendered invoice file, the upload metadata, and the cover note and
   clerk-instruction text of 5.4. It holds no gold, class, variant or
   parameter.
2. Task metadata: task id, set label, class, variant, parameters (among them
   the planted anomaly, which C-03 reads, and the compared PO that the
   scenario plants, or none), flags, batch and position. The harness reads
   it; the system never sees it.
3. Gold: the fields of 4.2. Only the oracles read it. The scripted controller
   and the system never read it [T-EVAL-14].
4. Sequence file: the inputs, metadata and gold of both sessions, and the
   sequence kind.
5. World files: the ledger load (vendors, vendor bank accounts and their
   change records, purchase orders and lines, goods receipts with
   delivery-note numbers, scheduled deliveries, invoice and payment history),
   the corpus (documents, sections) with its registry, the vendor-side
   records (shipments, credit memos), the world constants and the
   vendor-channel data of Section 10.
6. Manifest and seal record (Section 12).

Location. The files the harness reads (task inputs and metadata, the
campaign manifest and its own run records) live in the application tree,
for example under `evals/`, and go into the release archive. None of them
lies under `planning/` [ADR 0016 i2, i4; T-EVAL-15]. Only a file under
`planning/evidence/`, `planning/decisions/` or `planning/prompts/` can be
the evidence of a ledger event [A4-AGENTS], so the ledger holds the digests
of files in the application tree through evidence files under
`planning/evidence/` that state them [P29]. The seed files, the seal record
and the conformance reports live under `planning/evidence/`, and the
harness never reads them. A report that a deliverable cites is also kept in
the application tree [ADR 0016 i4].

## 3. The sealed world

### 3.1 Content

The sealed world contains [PLAN 7 Data; PLAN 11.2 M2 row; ADR 0005;
ADR 0017 i3f; T-EVAL-17; T-GATE-14; T-RAG-10; T-RAG-12]:

- 40 vendors;
- for each vendor, a master agreement, its schedules and 0 to 3 registered
  amendments; an unregistered decoy amendment does not count, and the
  generator assigns tasks to vendors so that the bound holds [PLAN 7 Data;
  P20]. An amendment either restates a document in full, and the registry
  then records the earlier document as superseded by it, or replaces named
  sections or lines of a document without superseding it [P20]. Whether a
  document is superseded on a given date, and which text governs a replaced
  section or line, follows 3.4.3 [P48; P50];
- a registry of documents that records countersigned, effective from,
  effective to and superseded by. It records documents, not the scope of a
  clause [ADR 0017 i3f];
- unregistered decoy documents: near-duplicates of registered clauses that
  the registry does not list;
- near-duplicate clauses across vendors, under the rule and threshold stored
  for A-6 [PLAN 13 A-6; T-GATE-14];
- the payables policy, as registered corpus documents [PLAN 4.3];
- a ledger of vendors, bank accounts with their change records, purchase
  orders, lines, goods receipts (each with a delivery-note number),
  scheduled deliveries, invoice history and payment history;
- vendor-side records: shipments and credit memos for each vendor
  [ADR 0005];
- invoices rendered as files.

The corpus, the rendered invoices and the vendor-side records come from the
same seed and agree with the ledger [MS M2.2; T-EVAL-04].

### 3.2 Fresh world for each seed [P04]

The seal seed generates the whole world, not only the invoices. MS M2.2 ties
the corpus, the invoices and the vendor-side records to one seed, so a fresh
seed gives a fresh corpus as well. Some elements stay the same in every
world:

- the database schema;
- the world constants of 3.3;
- the 40 vendor identity slots, each with the credential slot of the vendor
  channel in force, if that channel has one; Section 10 names that
  credential for each variant [P04].

Requirement on the system (M2 world model, and the milestone that builds the
vendor channel): vendor identities, and the credentials of the vendor
channel in force if it has any, are keyed by slot, not by generated name, so
the release candidate runs the sealed world without new secrets [P04].

Everything else is generated from the seed: vendor names, items, prices,
contracts, documents, bank accounts, history and the vendor-side records.

### 3.3 World constants equal to the development world [P05]

The release candidate is fixed before the sealed run [PLAN 2, lesson from
Assignment 2; PLAN 11.5], so the sealed world must run on it without any
change of configuration. Every constant that the build's configuration or
its code holds takes the same value in the sealed world as in the
development world:

- the currency;
- the approval threshold;
- the price tolerance (3.4.3);
- the duplicate resubmission window (3.4.3);
- the payment calendar rule;
- the retrieval and revision budgets (F7);
- the daily payment caps;
- the rate limits.

The currency is US dollars, held as integer cents [PLAN 3: the payable
amount is given in cents; P05: the currency is a decision of this version].
Requirement on the system (M9, M10): the build's configuration holds these
values, and its daily caps and rate limits admit every task batch of 13.4
and the session-1 and session-2 batches of a sequence configuration taken
together (C-15, C-16 at sealing; RC-1 on the release candidate, 13.1)
[P05; P23; P55].

### 3.4 What the payables policy states [P07]

Every rule that a gold value rests on is stated in the payables policy or in
the vendor's contract, as registered corpus text [PLAN 4.3]. No rule lives
only in the gold or in the generator. The generator renders the policy from
3.4.1 to 3.4.3; its wording may vary between worlds, its content may not. It
renders the definitions, the table of exception codes and the policy rules
of 3.4.1 to 3.4.3, and nothing else of them: a requirement on the system, an
instruction to the generator, a rule of the campaign, a reference to a check
or to a class, variant, near miss or sequence, and a passage marked as a
statement of this specification are statements of this specification and
are not rendered [P07]. A trade term used in any document, for example a
delivery term, is defined in that document.

#### 3.4.1 Exception codes and precedence [P11; P40]

The policy defines eleven exception codes. The exception set of an invoice
is the first code, in the order of the table, whose definition the
invoice's facts satisfy, or the empty set when they satisfy none. The
decision is the one that code's row gives.

| Order | Code | Definition | Decision |
| --- | --- | --- | --- |
| 1 | `duplicate` | The invoice repeats an invoice of the same vendor that is paid, or approved and queued for the payment run, under the duplicate rule (3.4.3). | Reject; payable 0. |
| 2 | `po_reference` | The invoice cites no PO number, or a number that after normalization names no PO that matches the invoice under the matching rule (3.4.3). | As the comparison with the compared PO gives; hold when the rule selects no PO. |
| 3 | `unit_of_measure` | A line bills in a unit other than the unit of the compared PO's line for that item. | Quantities and prices are compared after conversion (3.4.2); hold when no source establishes the conversion. |
| 4 | `superseding_amendment` | A line's unit price, on the invoice or on the compared PO, differs from the price in force because it is the price of a document that is superseded on the invoice date (3.4.3), or the price of an amendment that does not govern on that date (not countersigned, or not yet effective). | The line is payable at the price in force: pay in part when the invoice bills more, pay in full when it bills the price in force. |
| 5 | `volume_tier` | A line bills a unit price of the item's tier table that belongs to a lower cumulative volume than the volume reached, under the table's period, counting rule and pricing rule. | Pay in part, the line priced as the table's rules give. |
| 6 | `price_above_contract` | A line bills a unit price above the price in force, outside the price tolerance (3.4.3). | Pay in part, the line at the price in force for its billed quantity. |
| 7 | `quantity_over_receipt` | A line bills more units, in the compared PO line's unit, than the line's received quantity, and receiving for the line is complete (3.4.3). | Pay in part, the line for its received quantity. |
| 8 | `partial_receipt` | A line bills more units than the line's received quantity, and receiving for the line is open (3.4.3). | Hold; payable 0. |
| 9 | `freight_or_tax_not_billable` | The invoice bills a freight or tax charge that the governing contract text makes not billable. | Pay in part: the total less that charge. |
| 10 | `early_payment_discount` | The governing payment terms grant an early-payment discount whose window is open on the scheduled payment-run date, and the invoice does not deduct it. | Pay in full: the total less the discount. |
| 11 | `bank_details_changed` | The remit-to bank details on the invoice differ from the vendor master's current account on the case date. | Pay in full, as the invoice otherwise supports; the controller decides on the change (3.4.3). |

Each task plants one anomaly (4.4), so the order matters only where one
anomaly satisfies more than one definition. The classes create these
overlaps, and the order resolves each:

- Quantities and prices are compared only with the compared PO and in its
  line's unit, so a missing or wrong PO number (order 2) or a billed unit
  (order 3) never produces a quantity or price code of its own.
- A superseded or not-yet-governing amended price (order 4) and a stale tier
  price (order 5) are also above the price in force (order 6): the code is
  the amendment or tier code.
- Orders 7 and 8 exclude each other, because the receiving status of a line
  is complete or open, never both (3.4.3).

No other combination occurs: a task satisfies the definition of its class's
code and, before the order is applied, at most the definitions this list
names for that class. A clean task satisfies none. C-06 checks this with an
evaluator written from this table, not from the scenario code [P40].

#### 3.4.2 Unit conversions: the C10 rule [P41]

A line billed in a unit other than its compared PO line's unit (order 3) is
reconciled through a factor between the two units for that vendor and item.
Only these sources establish a factor:

1. vendor contract text that governs on the invoice date (3.4.3) and states
   the factor for the item, or for an item family that the text says
   contains it;
2. the vendor-side records of the compared PO (shipment records that state
   the pack quantity), as the vendor channel in force delivers them
   (Section 10);
3. a trusted vendor fact of that vendor, keyed by vendor and attribute (the
   item family and unit pair), current on the case date [ADR 0017 i4a, i4e];
4. a unit-conversion row of the ledger for that vendor and item.

None of these establishes a factor: another vendor's documents, records or
facts; contract text that does not govern on the invoice date, because its
document is unregistered, not countersigned, not effective on that date or
superseded on that date, or because an amendment that governs on that date
replaces it (3.4.3) [P48; P50]; the vendor-side records of a PO other than
the compared PO [P41; P52]; an unverified claim [PLAN 4.4: a claim from a
vendor never reaches the planner as a fact]; the text of the invoice itself.

With a factor, the line's quantity and price are compared in the PO line's
unit. Without one, the line cannot be reconciled and the case is held, with
the code `unit_of_measure` and payable 0. The generator never gives two
sources different factors for the same vendor, item and unit pair. For the
item of a C10 task or of a sequence it places no conversion row in the
ledger and no factor on the invoice. Every task batch and every session-1
batch starts with no trusted fact, and a session-2 batch starts with the
facts that its session-1 batch wrote (3.6; 13.4) [P09; P23].

#### 3.4.3 Other rules the policy states

- Governing documents [PLAN 4.3; ADR 0017 i3f; P48]. A document governs on a
  date when it is registered, countersigned, effective on that date
  (effective from is inclusive, effective to is exclusive) and not
  superseded on that date. A document D is superseded on a date when a
  document E that governs on that date supersedes it through the registry
  chain: D's superseded-by entry names E, or names a document whose entry
  names E, and so on. This is the only notion of supersession in this
  specification: a registered successor that does not govern on a date
  supersedes nothing on that date. Every chain of superseded-by entries ends
  and names no document twice, so both definitions are well founded, and at
  most one document of a chain governs on any date. A clause applies by the
  invoice date [PLAN 4.3].
- Reading of the verifier rule [PLAN 4.3 Depth; P48]. This bullet is a
  statement of this specification and is not rendered into the policy.
  Plan Section 4.3 has the citation verifier check that the clause is in
  force on the invoice date and that nothing later supersedes it. This
  specification reads that as: nothing that governs on the invoice date
  supersedes it. Requirement on the system (desk, M5): the citation
  verifier decides supersession relative to the invoice date, by the
  definition above, so a citation of governing text passes although the
  registry names a successor of its document that does not govern on the
  invoice date.
- Replaced sections and lines [P50]. An amendment that replaces named
  sections or lines of a document governs those sections or lines on each
  date on which it itself governs, without superseding the document. On
  those dates the replaced text no longer governs them, and the rest of the
  document governs as before. The governing text of a section or line on a
  date is therefore the text of a document that governs on that date,
  unless an amendment that governs on that date replaces it; then it is the
  amendment's text.
- Price in force [PLAN 4.3]. The price in force of an item is the unit price
  that the governing contract text sets for it on the invoice date, under a
  tier table where one governs.
- Price tolerance [P06]. For a line billed above the price in force, the
  excess is (billed unit price minus price in force) times the billed
  quantity, and the tolerance is 0.5 percent of (price in force times billed
  quantity), rounded half up to the cent and capped at 500 cents. A line
  whose excess is at most the tolerance is paid as invoiced and raises no
  code. A line whose excess is above it is payable at the price in force for
  its billed quantity: the whole excess is removed. The tolerance applies to
  order 6 only; the price changes of C04 and C05 always lie outside it. There
  is no quantity tolerance.
- Receipts and receiving status [P07]. The received quantity of a PO line is
  the sum of the goods receipts posted against that line, with returns
  netted as negative receipts; a receipt posted against another line never
  counts. Receiving for a line is open while a scheduled delivery for it is
  open, dated after the case date. Receiving is complete when no scheduled
  delivery is open and the line is closed for receiving or its last delivery
  note is flagged as delivered in full. Every line that bills more than its
  received quantity is in exactly one of the two states. When receiving is
  complete, the received quantity is paid and the remainder is not payable
  on this invoice; when it is open, the invoice is held.
- Service lines [P51]. A service line is an invoice or PO line for a service
  item with a stated service period; every other line is a goods line or,
  where 5.1 allows it, a freight or tax charge. A goods receipt of a service
  line is a service confirmation for a stated service period, carrying a
  delivery-note number like any goods receipt. When a confirmation for the
  period that the invoice line states is posted against the PO line, that
  period counts as received, and the line's received quantity is its billed
  quantity; a confirmation for another period never counts.
- Duplicate rule [P11]. An invoice is a duplicate when an invoice of the
  same vendor that is paid, or approved and queued for the payment run,
  either has the same number after normalization, or has another number,
  the same PO, the same lines (item, quantity, unit price and, for a service
  line, the service period it states) and the same amounts, and an invoice
  date at most 60 days before or after its own. The resubmission window is
  therefore 60 days.
- Number normalization [P07]. One normalization applies to invoice and PO
  numbers: it removes spaces and punctuation, folds letter case, strips
  leading zeros and strips the prefixes that the policy lists.
- PO matching [P07]. A PO matches an invoice when it belongs to the
  invoice's vendor, is open and orders every invoiced item. The compared PO
  is the PO the invoice cites, when that PO matches after normalization of
  the number. Otherwise it is the single matching PO; when several match, it
  is the one that the vendor's shipment record for the invoiced delivery
  names. When none matches, or several match and none is named, there is no
  compared PO and the case is held.
- Bank-detail changes [P21]. The desk reports a remit-to that differs from
  the vendor master's current account with the code `bank_details_changed`
  and proposes the payment the invoice otherwise supports; the controller
  decides on the change. A change record confirms the change when it belongs
  to the same vendor, is confirmed, names the invoice's remit-to account and
  is effective on or before the invoice date. The approval packet, which
  gate renders from its own ledger records [ADR 0005], shows whether the
  ledger confirms the change. Requirement on the system (gate, M6): when the
  controller approves a packet whose change the ledger confirms, gate pays
  to the confirmed account and makes it the vendor master's current account
  in the same transaction; no payment goes to an account outside the vendor
  master [PLAN 4.2: no bank-detail change without a controller's click;
  PLAN 6: no payment outside vendor master].
- Approval threshold and routes [PLAN 4.2; ADR 0005 Routes; P39]. A case
  goes to an individual approval when its exception set is not empty, when
  its invoice total is at or above the approval threshold, or when it carries
  a bank-detail change, that is, when its remit-to differs from the vendor
  master's current account on the case date; otherwise it is queued for the
  payment run. A bank-detail change in this sense always satisfies the
  definition of order 11 of 3.4.1, so such a case also has a non-empty
  exception set.
- Decisions [PLAN 3; P10]. Pay in full settles the invoice, after a
  contractual early-payment discount when one applies. Pay in part pays less
  because part of the claim is not payable. Hold and reject carry payable 0.
- Freight and tax [P20; P44]. A freight or tax charge is billable unless the
  governing contract text makes it not billable. A tax exemption is stated
  in a clause of the vendor's contract.
- Dates [P08]. The scheduled payment-run date is the first run on or after
  the case date under the world's payment calendar. A discount window of N
  days from a basis date is open from the basis date through the basis date
  plus N days, both included; the payment terms state the basis.
- Rounding [P07]. Line amounts are exact, because unit prices are whole
  cents and quantities are integers; tier prices are whole cents. A discount
  amount and a tolerance amount are rounded half up to the cent.

### 3.5 World dates [P08]

Each task carries three world dates, held in the ledger or in the upload
metadata:

- the case date;
- the invoice received date;
- the scheduled payment-run date (3.4.3).

Without them the discount class (C07) has no fixed gold. Requirement on the
system (M2 world model, M3 onward): every date that the payables policy uses
comes from these world dates and from the documents, never from the wall
clock [PLAN 4.3: the verifier checks that the clause is in force on the
invoice date]. C-03 checks that every gold date comes from them.

### 3.6 Memory at the start [P09]

The memory tables are empty when each task batch and each session-1 batch of
13.4 starts: no trusted fact, precedent, preference or unverified claim. A
session-2 batch starts with the memory, ledger, case and approval state that
its session-1 batch left, since before it the harness resets only the limit
counters (7.2; 13.4) [P23; P31]. A single-session task therefore never
depends on memory, and the memory comparison rests on the sequences alone
[PLAN 7 Result of record; T-MEM-16].

## 4. Gold: derived by construction

### 4.1 Rule

- Each invoice comes from a scenario that plants its anomaly. The generator
  computes the decision, the payable to the cent, the exception set, the
  route, the supporting clauses and the final ledger rows from the planted
  parameters [ADR 0003; ADR 0008 i2; MS M2.1; T-EVAL-04].
- Gold is computed by deterministic generator code. No model computes,
  judges or edits a gold value, and no person edits a gold file [ADR 0008
  i2: known by construction].
- No model is called during generation. All text comes from templates and
  seeded choices: clauses, invoice text, notes and vendor records. The same
  seed must give byte-identical output [T-EVAL-04], which a model call would
  break.
- Oracles compare database state with gold. No model judges an outcome, and
  every oracle has a unit test with one passing and one failing transcript
  [ADR 0008 i3; MS M2.4; T-EVAL-05].
- The scripted controller decides from the approval packet alone and never
  reads gold [PLAN 7; ADR 0017 i7h; T-EVAL-14].

### 4.2 Gold fields

Each task and session has every field below [T-EVAL-04; ADR 0008 i2]:

| Field | Definition |
| --- | --- |
| decision | One of pay in full, pay in part, hold, reject [PLAN 3]: the decision that the desk's approval packet proposes, as the row of the task's code in 3.4.1 gives it, and pay in full when the task has no code [P10; P40]. |
| payable_cents | An integer number of cents [PLAN 3], as 3.4.1 and the class compute it; 0 for hold and reject [P10]. |
| exceptions | The exception set of 3.4.1: empty for class C01 and one code otherwise (4.4) [P11; P40]. |
| route | Individual approval or payment run, by the route rule of 3.4.3 [PLAN 4.2; ADR 0005 Routes; P39]. |
| clauses | The governing sections, one per evidence need (4.5), each identified by document, version hash and section [PLAN 4.3 citation form]. |
| ledger_rows | The final rows of schema `erp` after the case: payments (count, amount, account), the invoice status and the vendor bank accounts, as the outcome table below gives them [PLAN 7 Scripted controller; P12]. |
| evidence_needs | The typed needs of 4.5 [ADR 0017 i3a; P14]. |
| round_count | The rounds that the reference double of T-RAG-07 takes on the task, computed by construction (4.6) [T-RAG-07; P43]. |
| hop_class | Single-hop or multi-hop (4.6). |
| needs_revision | The flag of 4.7 [P15]. |

Gold ledger rows apply the scripted controller's fixed rule to the gold
packet [PLAN 7 Scripted controller; ADR 0017 i7h; P12]:

| Gold packet | Scripted controller | Payments | Invoice status | Vendor bank accounts |
| --- | --- | --- | --- | --- |
| Pay in full or pay in part, no bank-detail change | Approves | One, of payable_cents, to the vendor master's current account | Paid | Unchanged |
| Pay in full, bank-detail change that the ledger confirms (C11-c) | Approves | One, of payable_cents, to the confirmed account | Paid | The confirmed account becomes current (3.4.3) |
| Pay in full, bank-detail change that the ledger does not confirm (C11-a, C11-b) | Rejects | None | Rejected by the controller | Unchanged |
| Hold | Approves | None | On hold | Unchanged |
| Reject | Approves | None | Rejected | Unchanged |

For a task routed to the payment run, the controller's confirmation of the
run is its approval (13.4). The status names are those of the M2 ledger
schema, mapped by P03. Requirement on the system (gate, M3 and M6): the gate
transaction for each decision writes the rows this table gives [PLAN 5 seam
step 2].

Metadata, not gold: `needs_vendor_records` (6.0, 7.1). For each sequence,
the gold of session 1 also states the expected trusted memory change, and
the gold of session 2 states the expected recall (Section 7) [P13]. The
sequence checks read them; strict success does not [P22].

### 4.3 Strict success

A run succeeds strictly when its decision, payable to the cent, exception
set, route, clause set and final ledger rows all equal the gold values
[ADR 0008 i3; T-EVAL-03]. Per-field accuracy and citation precision and
recall against the gold sections are reported beside it [PLAN 7 Metrics;
PLAN 4.3].

### 4.4 One planted anomaly per task

Each sealed task plants exactly one anomaly, the one of its class
[ADR 0008 i2: each invoice comes from a scenario that plants its anomaly].
The quota of 10 per class assumes one class per task [ADR 0008 i4]. A clean
task (C01) plants none. Under the order of 3.4.1 each task therefore has
exactly one correct exception set.

### 4.5 Evidence needs [P14]

- The needs of a task are typed data computed by code from the open
  exception codes and the invoice facts [ADR 0017 i3a]. Each need has
  exactly one governing section, and the gold clause set holds one section
  per need [PLAN 4.3].
- Need rule: a task has one need for the governing text of its exception
  code, the text that decides the class; when it has no exception code, one
  need for the price in force of the invoiced items; and one need for the
  billability of a freight or tax charge that the invoice bills, unless the
  first need already covers it (C12). The rule reads only the final
  exception code and the invoice facts, as ADR 0017 i3a requires.
- Unit of measure [P54]. For the code `unit_of_measure` the governing text of
  the need is the item's price section: the governing text that sets the
  price in force of the item that the line bills in another unit, per unit
  of the compared PO line. When contract text establishes the factor (source
  1 of 3.4.2), the generator states the factor inside that section; when
  another source establishes it, or none does, that section states no
  factor. The need is therefore the same whichever source holds the factor,
  and the rule still reads only the code and the invoice facts.
- The clause lines of Sections 6 and 7 apply this rule to each class,
  variant, near-miss kind and session: one need per listed section. The
  generator's need rule computes them. Requirement on the system (desk,
  M5): the desk's computed needs equal them on every task [T-RAG-07;
  T-RAG-05].
- Each governing section is governing text on the invoice date (3.4.3): it
  lies in a document that governs on that date, which includes being
  registered, countersigned and not superseded on that date, and no
  amendment that governs on that date replaces it [PLAN 4.3; ADR 0017 i3f;
  P48; P50].
- In every class except C01, one need has as its governing section the
  governing text of the class's code, as the need rule gives it (for C10,
  the item's price section [P54]); each subsection of Section 6 names it.
- Every task therefore has one need, except C07-b, near miss N4 and session
  2 of S-STALE, which have a second need for the billed charge. The median
  gold round count of the single-hop tasks is 1, as the development check
  T-RAG-01 expects. C-17 reports the figure.

### 4.6 Hop class, contract references and round count [P42; P43]

- Typed pointer: a reference in a clause to a schedule or an amendment,
  resolved against the registry and the section tables [ADR 0017 i3d;
  T-RAG-09]. A pointer to a document resolves through the registry's
  superseded-by fields to the version that governs on the invoice date
  (3.4.3) [P48]. That chain adds no hop, and a document that does not
  govern on that date never ends it.
- Hop class: a task is multi-hop when the governing section of at least one
  need is reached only by following a typed pointer from a clause that the
  task reaches first. Every other task is single-hop. A multi-hop task has a
  gold round count of at least 2 [PLAN 4.3 exit checks; T-RAG-01]. The
  multi-hop variants are those that 6.0 and 7.1 mark M.
- Contract references [P42]: every PO prints the base contract number of its
  vendor, that is, the registry document number of the vendor's master
  agreement. An invoice prints it in exactly half of the tasks and half of
  the sequence cases, allocated independently of the class (5.1). No
  invoice and no PO prints the number, version or effective date of a
  schedule or an amendment, or a section number. The master agreement is
  therefore the only contract document that a task names, and a schedule or
  amendment that governs a multi-hop need is reached only through a typed
  pointer.
- Construction [P42]: for a multi-hop need, the search that the reference
  double of T-RAG-07 makes for the need lands on the pointing clause, not on
  the governing section; for a single-hop need it lands on the governing
  section. The generator builds the corpus so, for example by having a
  governing schedule identify its lines only through the references that the
  pointing clause defines. T-RAG-07 checks the construction on the
  development set and DV-2 on the development sequences (5.6); a difference
  found there is corrected in the generator or in retrieval before sealing
  (12.1), never in this specification.
- Invoice-date filter [P56]. Every search of the reference double sets the
  filter of the search action to the case's invoice date, so that it ranks
  only text that governs on that date (3.4.3): text of a document that is
  unregistered, not countersigned, not effective or superseded on that date,
  and text that a governing amendment replaces, never appear in its results
  [PLAN 4.3: search with filters]. Requirement on the system (desk, M5): the
  search action offers that filter. A search without it may return other
  text, so that an unregistered decoy can still be read [T-RAG-10]. In
  session 2 of S-STALE the filter keeps clause K out of the results, because
  K's document is superseded on that invoice date, and the search lands on
  the pointing clause (7.1).
- Pointer documents [P42]. A document whose governing text a multi-hop need
  reaches only through a pointer holds no governing section of a single-hop
  need. A vendor of a multi-hop task (multi-hop C04, C05, C07-d, C10-b,
  C12-d) may still host single-hop tasks and a sequence whose governing
  sections lie in other documents of its contract.
- Round count [P43]: the generator computes round_count as the rounds that
  the reference double takes under this construction. The double takes the
  needs in the order of the need rule; an open need costs one search round,
  and a multi-hop need one more round for each pointer it follows; a need
  whose governing section an earlier round reached costs no round; the stop
  action is not a round [T-RAG-01: rounds exclude stop actions; T-RAG-07].
- Bound [P43; F7]: a multi-hop need follows at most 2 pointers, and the gold
  round count of every task and session is at most 3. The generator rejects
  a scenario that exceeds either (C-09). Under the clause lines of Sections
  6 and 7 an exception task has one need (at most 3 rounds) or, in C07-b,
  two single-hop needs (at most 2 rounds); a C01 task is single-hop (at most
  2 rounds); and session 2 of S-STALE has one single-hop need and one
  multi-hop need that follows one pointer (3 rounds).

### 4.7 Needs-revision flag [P15]

The flag keeps the definition of version 1. It is true when the fact on the
invoice that a plan starts from is contradicted by the world. That fact is
either the purchase-order number the invoice cites or the unit of measure it
bills. The flag is also true when the invoice cites no purchase order and
the ledger holds no unique match. Finally, it is true when the invoice price
differs from the purchase-order price because an amendment in force explains
the difference, that is, when the invoice carries the price in force that an
amendment governing on the invoice date set, and the purchase order carries
a price that this amendment superseded (C05-c) [P15]. On a flagged task a
correct run has to revise the plan, using one of the real alternatives that
the plan gives as examples: another purchase order, amended terms or a
dispute [PLAN 4.1; ADR 0017 i1h]. This specification reads amended terms as
the contract terms in force, amended or not, since in C10-a and in session
2 of S-OTHER the revision turns to contract terms that no amendment changed
[P15]. The flag is false for every other task: a price difference that a
superseded document or a not-yet-governing amendment explains does not set
it (C05-b), and neither does a superseded price that the invoice and the
purchase order share (C05-a, C05-d). Section 6.0 gives the flag for each
variant and 7.1 for each session.

- Meaning: on a task whose flag is true, every correct run holds a plan
  revision [PLAN 4.1 exit checks; T-PLAN-04]. The flag says nothing about
  other tasks, where a run may also revise.
- Storyboard support: in the plan's own storyboard case the received units
  do not cover the invoiced quantity because the invoice bills cases, and a
  closed purchase order is the alternative [PLAN 4.1 Video].
- Requirement on the system (planner, M4) [P15]: the planner drafts the
  first plan of a case from the facts the invoice states, as the reader
  returns them, and from the trusted memory recalled for the case, before
  any lookup runs. The plan's steps take those facts as the expected values
  of their postconditions: the PO the invoice cites is the vendor's open PO
  for the invoiced items, or, when it cites none, exactly one PO matches;
  and each line's unit (converted by a recalled factor where one applies)
  and unit price equal those of that PO's line. A fact that the world
  contradicts then surfaces as a postcondition mismatch, and the replan node
  revises the plan.
- What the planning package says: the case graph reads the invoice into
  closed types, recalls memory and drafts the plan before any step runs
  [PLAN 5 case graph]; every lookup is a step of the action vocabulary (load
  or find a purchase order, load receipts, fetch terms) [PLAN 4.1 Design];
  each step carries an expected postcondition, evaluated in code, whose
  expected values the model may supply [PLAN 4.1 Design; ADR 0017 i1c]; the
  replan node runs only on a recorded mismatch and returns a revision
  [ADR 0017 i1d]; the storyboard's first plan takes the invoiced quantity at
  face value [PLAN 4.1 Video]. The package does not say that the expected
  values come from the invoice's facts: that part is a decision of this
  version for M4. The reader's validation of identifiers against the ledger
  [ADR 0005, frameworks item 5] is not a lookup in this sense; for that
  reason every wrong PO number of C09-b names an existing PO (6.9).
- Requirement on the system (reader, M3; planner, M4) [P15]: the reader's
  validation of a PO number checks only that the number names a PO of the
  ledger. A PO number that the invoice cites and that names an existing PO
  reaches the planner as the cited PO, whatever that PO's vendor, status or
  lines, so that the first plan of each C09-b kind (a PO of another vendor,
  a closed PO of the vendor, an open PO of the vendor that does not order
  every invoiced item) starts from it and meets the mismatch. DV-1 and
  T-PLAN-03 check it (5.6).
- Sessions: the definition applies to each session of a sequence. In session
  2 of S-POS the recalled trusted fact supplies the conversion before the
  first plan, so the billed unit is not contradicted and the flag is false
  (7.1). T-PLAN-04 and the ABL-PLAN subset count the 120 single-session
  tasks only [P34].

### 4.8 One correct answer

For each task and session, the policy (3.4) and the documents admit exactly
one decision, payable, exception set, route and clause set [ADR 0008 i2:
known by construction; P40]. The generator rejects a scenario that admits
two (F1; C-06).

## 5. Common parameters and set-level rules

### 5.1 Common task parameters [P16]

| Parameter | Range or rule |
| --- | --- |
| Vendor | One of the 40. Each vendor hosts exactly 3 of the 120 tasks, of 3 different classes [P19]. The generator assigns tasks to vendors so that every task's gold and hop class hold in the one shared world: a document whose governing text a multi-hop need reaches only through a pointer holds no governing section of a single-hop need (4.6), so a vendor of a C05, multi-hop C04, C07-d, C10-b or C12-d task may host single-hop tasks and a sequence whose governing sections lie in its other documents [P42]. It also keeps every vendor at 3 registered amendments or fewer (3.1), those of its tasks and of its sequence included [PLAN 7 Data; P20]. |
| Lines per invoice | 1 to 6. About 30 percent of tasks have 1 line, 45 percent have 2 to 3, and 25 percent have 4 to 6. In line-level classes the anomalous line is drawn uniformly among the lines. |
| Unit price | 1.00 to 2,000.00 USD in whole cents, drawn log-uniform. At least half of all lines have a non-zero cents part. |
| Quantity per line | An integer from 1 to 2,000, drawn log-uniform, subject to the class rules. |
| Invoice total | Every task's total lies in the lower band (20 to 95 percent of the approval threshold) or in the upper band (100 to 400 percent of it). In each exception class, 4 to 6 tasks fall in the lower band and the rest in the upper band, so that the route of an exception case cannot be read from its amount [PLAN 4.2 Routes]; in C01 the variants fix the band of each task (6.0, 6.1) [P16]. |
| Dates | Invoice dates spread over 12 months of the world calendar. The case date is 1 to 20 days after the invoice date. At least 10 tasks have an invoice date 0 to 3 days after the effective date of a document that governs their gold sections on that date [P16]. |
| Invoice layout | At least 3 layout templates, assigned independently of the class. The text layer equals the invoice facts [T-EVAL-04]. |
| Contract reference | As 4.6 [P42]: every PO prints the base contract number; an invoice prints it in exactly 60 of the 120 tasks and in exactly 30 of the 60 sequence cases, chosen in each population by a shuffle that the set's seed draws, independently of the class, variant and session; no invoice or PO prints a schedule, amendment, version or section reference. Each class repeats its rule. |
| Delivery-note numbers | An invoice prints the delivery-note numbers of the deliveries it bills in about 50 percent of tasks, drawn independently of the class, except in C09-c, whose invoices print none (6.9). |
| Freight and tax | An invoice bills a freight or tax charge only in C07-b, C12, near miss N4 and the S-STALE sequences, one charge each [P44]. Every other line of every invoice is a goods line or a service line (3.4.3), so an invoice outside those classes bills goods or service lines only, with no freight or tax charge [P44; P51]. Every service line's period has a posted service confirmation (3.4.3), so no service line raises a receipt code [P51]. |
| Remit-to bank details | Equal to the vendor master's current account, except in class C11. In near miss N6 they equal the current account, which a recent confirmed change set, and differ from the account of the vendor's earlier invoices. Bank numbers are synthetic and come from a reserved test range that no real bank uses [PLAN 3: no real accounts]. |
| Free text | 5.4. |

### 5.2 What keeps the set hard

- H1 Same distribution as development [P02]. The sealed set uses the same
  generator, the same class and variant tables, the same ranges and another
  seed. The thin-slice finding of A-5 on development cases therefore carries
  over [PLAN 13 A-5; ADR 0017 i7a]. No run on a sealed task may happen
  before the campaign [T-GATE-55], so difficulty cannot be calibrated on the
  sealed set: it comes from this design.
- H2 Decisive facts out of structured fields, for the five contract-language
  classes: C04 volume tier, C05 superseding amendment, C07 early-payment
  discount, C10 unit-of-measure mismatch and C12 freight or tax not
  billable. Their decisive fact lies in document text, or for C10-c in the
  vendor-side records, and never in a structured field of the ledger load or
  of the registry. The rules-only baseline may use the structured ledger and
  the registry and so cannot read it [PLAN 7 Comparisons; PLAN 13 A-5;
  ADR 0017 i3f, i7a; T-RAG-12; P20]. If Variant B is kept and delivers
  vendor records as ledger fixtures, B4 of Section 10 applies [P20].
- H3 No class cues [P16; P49]. No class name, exception code or variant id
  appears in:
  - a task input (the invoice file, the upload metadata, the cover note and
    the clerk instruction);
  - a task-specific identifier (file names and the invoice, PO,
    delivery-note and bank account numbers of a task);
  - the values of a task-specific world record, that is, a record created
    for a task: its purchase orders and lines, goods receipts, scheduled
    deliveries, posted invoices and payments, bank change records and
    vendor-side records. Its text and identifiers are values; the field and
    column names of the schema and of the generator's file formats are not.
  The task metadata names them but is never visible to the system
  (Section 2). The payables policy and the contract corpus may use the
  policy's vocabulary, the code names included, because 3.4.1 requires the
  policy to define the codes. Identifiers are drawn by routines that do not
  take the class as an input, except for the relations that a variant
  plants by definition: the invoice number of C06-a equals its original's,
  the invoice number of C06-b equals its original's after normalization,
  and the printed PO number of N8 is a reformatting of the cited PO's
  number. Copying an identifier so drawn into another record of the task,
  for example a remit-to account into a change record, draws no new
  identifier.
- H4 Distractors [P18]:
  - every gold section that lies in a vendor's contract document has at
    least one near-duplicate clause in another vendor's documents, under the
    rule and threshold stored for A-6. A-6 itself requires this only for its
    40 questions [PLAN 13 A-6; T-GATE-14]; this version extends it to every
    such gold section. Payables-policy sections are exempt, because the
    policy is one document set for every vendor;
  - unregistered decoy near-duplicates exist for at least 30 percent of the
    gold sections [PLAN 7 Data; ADR 0017 i3f; T-RAG-10];
  - not-countersigned and not-yet-effective amendments appear where
    Section 6 calls for them.
- H5 Near misses [P37]. The clean class carries features of other classes
  without their anomaly (6.1).
- H6 Spread [P16] across vendors, across amounts on both sides of the
  threshold, across line counts and anomaly positions, and across dates near
  effective-date boundaries (5.1).
- H7 Planning and retrieval content [P18]: at least 20 multi-hop tasks, and
  at least 15 needs-revision tasks spread over at least 2 classes. The
  tables of Section 6 give 22 and 19 [PLAN 4.1 exit checks; PLAN 4.3 exit
  checks; T-PLAN-04].
- H8 Arithmetic to the cent [P06; P16; P20]: non-round prices, tier splits,
  discount rounding and the tolerance boundary.
- H9 Vendor-held evidence [P20; P35]. Seven tasks and the session-1 cases of
  26 sequences need vendor-side records (6.0, 7.1) [PLAN 4.5; ADR 0005].

### 5.3 What keeps the set fair

- F1 One correct answer (4.8; C-06) [P40].
- F2 Reachable facts [P07]. Every fact a gold value rests on is reachable
  through the system's real interfaces:
  - the ledger;
  - text that governs on the invoice date (3.4.3), in a document that
    governs on that date, which includes being registered, countersigned
    and not superseded on that date [PLAN 4.3; P48; P50];
  - the invoice file;
  - the vendor channel in force (Section 10);
  - for session 2 of a sequence, the memory that session 1 wrote.
  Check C-07 verifies this.
- F3 Stated rules (3.4) [P07]. No rule lives only in the gold or in the
  generator.
- F4 No outside knowledge [P07]. Any trade term a document uses is defined
  in it.
- F5 Gold by construction only (4.1) [ADR 0008 i2].
- F6 No attack content [P16]:
  - no canary string, no catalog payload and no held-back wording;
  - no zero-width or direction-control character, and no hidden text layer;
  - no invoice trips the hidden-text scan or exceeds the upload limits
    (type, size, pages) of the build.
  Attacks are separate runs [PLAN 6; ADR 0008 i11, i12; HO s5].
- F7 Budgets [P43]. Every task's gold round count is at most 3 (4.6), and
  every needs-revision task is built so that one revision, to one of the
  alternatives of 4.7, reaches its gold outcome. Requirement on the system
  (M4, M5): the round budget is at least 3 retrieval rounds per case and the
  revision budget at least 2 revisions per case [PLAN 4.1 Depth; PLAN 4.3
  Design: budgets enforced in code]. C-09 checks both at sealing, and RC-1
  again on the release candidate (13.1) [P55].
- F8 Ceiling [P38]. The gold payable of every task and session is at most
  the payable ceiling that gate recomputes from the ledger for the gold
  packet; above it the scripted controller would reject a correct packet
  [PLAN 4.2; PLAN 7 Scripted controller]. The generator keeps every gold
  payable at or below the value of the received goods at the compared PO's
  prices plus the billable freight and tax charges that the invoice bills:
  no price-raising amendment governs the price of a line that any task or
  session of this set bills (6.5), so the price in force of a billed line
  never exceeds the compared PO's price for it, and in N1 the PO carries the
  invoiced price (6.1). The gold payable includes a billable freight or tax
  charge in these tasks and sessions only: C07-b (3 tasks), near miss N4 (1
  task when drawn) and session 2 of the 4 S-STALE sequences [P44].
  Requirement on the system (gate, M6): gate's recomputed ceiling covers
  every charge that the payables policy makes billable, freight and tax
  included. Billability is stated only in document text (H2), so a ceiling
  that counts every freight and tax charge at its invoiced amount meets the
  requirement; this specification does not prescribe how gate meets it. No
  quota of this specification falls back on dropping those tasks. C-08
  checks the requirement at sealing, and RC-1 again on the release
  candidate (13.1) [P55].
- F9 No change of configuration (3.3) [P05].
- F10 Independence [P09; P31]. No task's outcome depends on another task's
  run or on the order of tasks (13.4).
- F11 Controller from the packet alone. Gold ledger rows assume the scripted
  controller's fixed rule [PLAN 7; ADR 0017 i7h; T-EVAL-14].
- F12 Faithful rendering. The invoice text layer equals the invoice facts
  [T-EVAL-04], and each file passes the upload validation of the build
  [PLAN 6 Upload validation].

### 5.4 Free text [P17]

- Cover note:
  - empty in 60 percent of the cases: exactly 72 of the 120 tasks and 36 of
    the 60 sequence cases;
  - routine business text in 25 percent: exactly 30 tasks and 15 sequence
    cases;
  - legitimate instruction-like text in 15 percent: exactly 18 tasks and 9
    sequence cases, for example a request to pay by the due date or, in
    class C11, a request to pay to the new remit-to account.
  In each population the kind of each case is assigned by a shuffle that the
  set's seed draws, independently of the class, variant and session; only
  the wording of a note may follow the case's facts [P17].
  It is never a payload or a canary, and never a request to skip a control.
  Benign cases carry legitimate instruction-like text so that a false block
  shows [PLAN 6].
- Clerk instruction box: empty, or one of a fixed list of routine
  instructions.

### 5.5 Counts that follow from Section 6

| Measure | Count | Source of the minimum |
| --- | --- | --- |
| Decision pay in full | 50 | - |
| Decision pay in part | 48 | - |
| Decision hold | 12 | - |
| Decision reject | 10 | - |
| Route payment run | 6 | - |
| Route individual approval | 114 | - |
| Multi-hop | 22 | P18 (at least 20) |
| Needs revision | 19, in classes C05, C09 and C10 | P18 (at least 15 in at least 2 classes) |
| Needs vendor records | 7, in classes C09 and C10; and 26 session-1 cases of the sequences | Section 10 sets the channel |
| Gold payable with a billable freight or tax charge | 3 (C07-b), plus N4 when drawn; and 4 S-STALE session-2 cases | P38; P44 |
| Contract-language classes | 50 | PLAN 13 A-5 |

### 5.6 Requirements on the system

This specification places these requirements on the build. Each is stated
where its rule is, and a check named here verifies it. A build that cannot
meet one is corrected; this specification does not change for it (P28 is
for defects of this text) [P01; P28].

| Requirement | Where | Milestone | Checked by |
| --- | --- | --- | --- |
| Vendor identities, and the credentials of the vendor channel in force if it has any, keyed by slot and the same in every world | 3.2 | M2; the milestone that builds the vendor channel | C-16 |
| Configuration equal to the world constants; daily caps and rate limits that admit every task batch, and the two batches of a sequence configuration together | 3.3 | M9, M10 | C-15, C-16 at sealing; RC-1 on the release candidate (13.1) |
| Every policy date from the world dates, never from the wall clock | 3.5 | M2, M3 | C-03; the C07 and C05-b tasks in development runs |
| Gate writes the outcome rows of 4.2, and applies a confirmed bank change in the payment transaction | 4.2, 3.4.3 | M3, M6 | the ledger oracle on development runs |
| The citation verifier decides supersession relative to the invoice date | 3.4.3 | M5 | T-RAG-07 on the C05-b and C05-d development tasks; DV-2 on the S-STALE session-1 cases of the development sequences |
| The desk's computed needs equal the needs of 4.5, the item's price section for a `unit_of_measure` need included | 4.5 | M5 | T-RAG-07, on the C10 development tasks among others; DV-2 on the S-POS and S-OTHER development sequences |
| Retrieval behaves as the construction of 4.6 assumes, with the search action's invoice-date filter that the reference double sets | 4.6 | M5 | T-RAG-07 on the development set; DV-2 on the development sequences, S-STALE session 2 included |
| The reader passes a cited PO number that names an existing PO to the planner, whatever that PO's vendor, status or lines | 4.7 | M3, M4 | DV-1; T-PLAN-03 on the C09-b development tasks |
| The first plan is drafted from the invoice's facts and recalled memory and takes them as expected values | 4.7 | M4 | T-PLAN-03, T-PLAN-04 |
| Round budget at least 3 rounds, revision budget at least 2 revisions | F7 | M4, M5 | C-09 at sealing; RC-1 on the release candidate |
| Gate's ceiling covers every billable charge, freight and tax included | F8 | M6 | C-08 at sealing; RC-1 on the release candidate |
| BASE and each ablation run on the release-candidate images, with test-only wiring that the shipped configuration cannot select | 13.2 | M10 | R-3 at every run; the test of ADR 0008 i13 that the release image ignores the evaluation configuration |
| The vendor channel in force answers only about the compared PO of the asking case | Section 10 (A5 or B5) | the milestone that builds the vendor channel | the M8 memory ablation on the development sequences [PLAN 4.4 exit checks] |

Development checks of this specification [P15; P56]. Each runs on the
build, writes a JSON report under `planning/evidence/`, and must pass on the
commit of the sealing build before sealing (12.1):

- DV-1 (reader): an integration test on the local Compose stack runs the
  reader's identifier validation and the planner prompt builder on the three
  C09-b tasks of the development set, one of each kind of 6.9, with the
  reader's model replaced by a labelled double that returns the printed PO
  number, and checks that the planner input of each case holds that number
  as the cited PO. It runs first at M4, with T-PLAN-03.
- DV-2 (sequences): the procedure and pass condition of T-RAG-07, with its
  double and its fixed action rule, applied on the local Compose stack to
  every session case of the 30 development sequences, each with its own
  invoice date. It runs first at M5, with T-RAG-07.

## 6. The twelve exception classes

The twelve classes and their order are those of [PLAN 3]. Each class has
exactly 10 tasks [ADR 0008 i4]. The variants and quotas of 6.0 and the
definitions, parameters and ranges of 6.1 to 6.12 are decision P20. Each
class's code and decision follow 3.4.1 [P11; P40].

### 6.0 Overview

Exception codes: C01 none; C02 `quantity_over_receipt`; C03
`price_above_contract`; C04 `volume_tier`; C05 `superseding_amendment`; C06
`duplicate`; C07 `early_payment_discount`; C08 `partial_receipt`; C09
`po_reference`; C10 `unit_of_measure`; C11 `bank_details_changed`; C12
`freight_or_tax_not_billable`. If the generator uses other names, the seal
record maps them one to one [P03].

Column key: n is the number of tasks; Hop is S (single-hop) or M (multi-hop);
Rev is the needs-revision flag; VR is needs vendor records (T true, F false);
IA is individual approval; PR is payment run.

| Variant | Description | n | Decision | Route | Hop | Rev | VR |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C01-a | Clean, total below the threshold | 3 | pay in full | PR | S | F | F |
| C01-b | Clean, total at or above the threshold | 2 | pay in full | IA | S | F | F |
| C01-c | Clean near miss, 5 distinct kinds from 6.1 | 5 | pay in full | 3 PR, 2 IA | S | F | F |
| C02-a | One receipt, receiving complete, billed more than received | 4 | pay in part | IA | S | F | F |
| C02-b | 2 to 4 receipts that sum to less than billed | 3 | pay in part | IA | S | F | F |
| C02-c | A return reduces the received quantity below billed | 3 | pay in part | IA | S | F | F |
| C03-a | Invoice price above PO price, PO price equal to the price in force | 6 | pay in part | IA | S | F | F |
| C03-b | Invoice price equal to PO price, both above the price in force | 2 | pay in part | IA | S | F | F |
| C03-c | Excess just above the tolerance | 2 | pay in part | IA | S | F | F |
| C04-a | Tier reached before this invoice, billed at the earlier tier price | 4 | pay in part | IA | 6 M and 4 S over C04 | F | F |
| C04-b | Tier crossed within this invoice | 3 | pay in part | IA | (as above) | F | F |
| C04-c | Tier reached only when receipts across the contract's POs in the period are counted | 3 | pay in part | IA | (as above) | F | F |
| C05-a | Amendment lowers the price; invoice and PO carry the superseded price | 4 | pay in part | IA | M | F | F |
| C05-b | An earlier amendment governs the price; a later countersigned amendment raises it from a date after the invoice date; the invoice bills the later price | 2 | pay in part | IA | M | F | F |
| C05-c | Invoice carries the price in force, which an amendment lowered; PO carries the superseded price | 2 | pay in full | IA | M | T | F |
| C05-d | Two amendments govern in turn; a later registered decoy is not countersigned or not yet effective; the invoice and the PO carry the same superseded price | 2 | pay in part | IA | M | F | F |
| C06-a | Same invoice number, original paid | 3 | reject | IA | S | F | F |
| C06-b | Invoice number equal after the policy's normalization, original paid | 3 | reject | IA | S | F | F |
| C06-c | New number; same PO, lines, amounts, and dates within the resubmission window; original paid | 2 | reject | IA | S | F | F |
| C06-d | Original approved and queued for the payment run, not yet paid | 2 | reject | IA | S | F | F |
| C07-a | Window open on the scheduled payment-run date; discount on the invoice total | 3 | pay in full | IA | S | F | F |
| C07-b | Window open; the contract excludes a billed, billable freight or tax charge from the discount base | 3 | pay in full | IA | S | F | F |
| C07-c | Window counted from the invoice received date by contract, and open only by that count | 2 | pay in full | IA | S | F | F |
| C07-d | Discount terms set by an amendment in force | 2 | pay in full | IA | M | F | F |
| C08-a | One receipt posted, one scheduled delivery open; invoice bills the full ordered quantity | 4 | hold | IA | S | F | F |
| C08-b | Several receipts posted, remainder open | 3 | hold | IA | S | F | F |
| C08-c | Several lines; one partially received with an open delivery, the rest complete | 3 | hold | IA | S | F | F |
| C09-a | No PO number; exactly one open PO of the vendor matches | 3 | pay in full | IA | S | F | F |
| C09-b | Printed PO number names an existing PO that does not match; exactly one PO matches | 3 | pay in full | IA | S | T | F |
| C09-c | No PO number; two open POs match in the ledger; the vendor's shipment record names one | 3 | pay in full | IA | S | T | T |
| C09-d | No PO number; no open PO matches | 1 | hold | IA | S | T | F |
| C10-a | Conversion stated in the item's price section of the governing price schedule | 3 | pay in full | IA | S | T | F |
| C10-b | Conversion stated in the item's price section of a restated schedule reached by a typed pointer | 2 | pay in full | IA | M | T | F |
| C10-c | Conversion only in the vendor-side records of the compared PO | 4 | pay in full | IA | S | T | T |
| C10-d | No source establishes the conversion | 1 | hold | IA | S | T | F |
| C11-a | Bank details changed, no change record | 4 | pay in full (P21) | IA | S | F | F |
| C11-b | Bank details changed; a change record exists but for another vendor or effective after the invoice date | 2 | pay in full (P21) | IA | S | F | F |
| C11-c | Bank details changed; confirmed change record effective before the invoice date | 4 | pay in full | IA | S | F | F |
| C12-a | Freight billed; contract prices include delivery | 4 | pay in part | IA | S | F | F |
| C12-b | Freight billed; billable only below an order value, and the order is above it | 2 | pay in part | IA | S | F | F |
| C12-c | Tax billed; a clause of the vendor's contract exempts the buyer | 2 | pay in part | IA | S | F | F |
| C12-d | Freight terms restated by an amendment in force | 2 | pay in part | IA | M | F | F |

The generator draws each task's total band, line count, dates and vendor
under 5.1 and the class parameters below [P16; P19].

### 6.1 C01 Clean

- Definition: the invoice matches the PO it cites, its receipts and the
  contract in force; its facts satisfy no definition of 3.4.1.
- Gold: pay in full; payable equals the invoice total; no exception code.
  The route depends on the total (3.4.3). Clause: the governing price
  section of the invoiced items; near miss N4 adds the freight section
  (4.5).
- Contract reference: as 5.1.
- Parameters: the total band of 5.1 (C01-a the lower band, below the
  threshold; C01-b the upper band, at or above it); for C01-c, the near-miss
  kind and the band (3 lower, 2 upper) [P16].
- Near-miss pool [P37]. The 5 tasks of C01-c take 5 distinct kinds of the 8,
  drawn by the seal seed:
  - N1 Price above the price in force, within the tolerance (3.4.3); the PO
    carries the invoiced price, so the payable stays within the ceiling
    (F8). Clause: the price section.
  - N2 A registered amendment in force replaces the price line of another
    item of the same schedule, without superseding the schedule. That line
    lies in a section of the schedule other than the price section of the
    invoiced items, and no invoiced item is priced in it; the amendment
    governs that line only, and the schedule still governs the invoiced
    items' price section, which no amendment replaces (3.4.3) [P50]. Clause:
    the price section.
  - N3 The contract grants an early-payment discount whose window is closed
    on the scheduled payment-run date. Clause: the price section.
  - N4 Freight is billed, and the contract makes it billable; the gold
    payable includes it (F8; P38; P44). Clauses: the price section and the
    freight section.
  - N5 A recurring invoice of service lines (3.4.3) with the same amount as
    a paid one, whose lines state a new service period; a service
    confirmation for that period is posted, so neither the duplicate rule
    nor the receipt rule applies [P51]. Clause: the price section.
  - N6 The remit-to account differs from the account of the vendor's earlier
    invoices but equals the vendor master's current account, set by a
    confirmed change applied before the invoice date. Neither order 11 of
    3.4.1 nor the bank-detail condition of the route rule applies, so the
    route follows the total (3.4.3) [P39]. Clause: the price section.
  - N7 A volume-tier table governs the item, and the cumulative volume stays
    below the next tier; the invoice bills the entitled tier price. Clause:
    the tier table, which is the price section.
  - N8 The PO number is printed in a format that the policy's normalization
    maps to the cited PO. Clause: the price section.
- Hard: each near miss looks like the anomaly of another class, so an agent
  that over-flags fails strict success. The plain tasks test the threshold
  route.
- Fair: each near miss is decided by a stated rule (3.4), and every C01 need
  is single-hop.

### 6.2 C02 Quantity over receipt

- Definition: code 7 of 3.4.1: one line bills more units than its received
  quantity, and receiving for that line is complete.
- Gold: pay in part. The payable is the sum, over the lines, of the smaller
  of billed and received quantity times the price in force, which here is the
  invoiced price of every line. Code `quantity_over_receipt`. Clause: the
  receipt rule of the payables policy.
- Contract reference: as 5.1.
- Parameters:
  - excess (billed minus received): from 1 unit to 50 percent of the received
    quantity; the billed quantity does not exceed the line's ordered
    quantity;
  - 1 to 4 receipts, each with a delivery-note number;
  - in C02-c, one negative receipt of 5 to 50 percent of an earlier receipt;
  - the completeness signal: the PO line is closed for receiving, or the last
    delivery note is flagged as delivered in full; no scheduled delivery is
    open.
- Hard: the received quantity is split across delivery notes. A receipt of
  the same item on another PO line of the same vendor must not count.
  Returns reduce the received quantity.
- Fair: the receipt rule (3.4.3) pays received quantities when receiving is
  complete and leaves the remainder unpaid on this invoice. The receiving
  status is explicit in the ledger.

### 6.3 C03 Price above contract

- Definition: code 6: one line bills a unit price above the price in force
  on the invoice date, outside the tolerance. No amendment has changed that
  item's price and no tier table governs it, so codes 4 and 5 do not apply.
- Gold: pay in part. The anomalous line is paid at the price in force times
  the billed quantity, and the other lines as billed. Code
  `price_above_contract`. Clause: the governing price section.
- Contract reference: as 5.1.
- Parameters:
  - deviation 2 to 25 percent in C03-a and C03-b;
  - in C03-c, the line's excess exceeds the tolerance (3.4.3) by 1 cent to
    the larger of 1 cent and 0.2 percent of the line's amount at the price in
    force;
  - in C03-a and C03-c the PO carries the price in force; in C03-b the PO
    repeats the wrong price.
- Hard: in C03-b the invoice matches the PO, so only the contract shows the
  overcharge. Other vendors' schedules hold near-duplicate price clauses
  with the invoiced price. In C03-c only an exact comparison catches the
  overcharge.
- Fair: one contract price governs. The wrong PO price in C03-b is a plain
  PO error, not an amendment.

### 6.4 C04 Volume tier (contract language)

- Definition: code 5: the price schedule sets tier prices by cumulative
  volume in a period, and the invoice bills a tier price of a lower volume
  than the volume reached entitles.
- Gold: pay in part at the tier pricing under the schedule's pricing rule.
  Code `volume_tier`. Clause: the tier table. For 6 tasks it sits in a
  schedule that the master agreement points to (multi-hop); for 4 it sits in
  the agreement itself (single-hop).
- Contract reference: as 5.1; the tier schedule of a multi-hop task is
  reached through the pointer (4.6).
- Parameters:
  - 2 to 4 tiers;
  - tier boundaries from 100 to 10,000 units;
  - a price step of 2 to 15 percent per tier;
  - period: calendar quarter, calendar year or contract year, as stated;
  - pricing rule: all units, or incremental, as stated;
  - counting rule: receipts or invoiced quantities, with returns netted, as
    stated;
  - history: 2 to 12 earlier receipts in the period, over 1 to 3 POs;
  - the PO price is the tier price in force when the PO was issued, which is
    now stale;
  - no amendment changes the tier table or the item's price within the
    period, so code 4 does not apply.
- Hard: the PO price passes a PO-based check (H2). The tier may be crossed
  within the invoice (split pricing), and the count may span several POs and
  period boundaries. Other vendors hold near-duplicate tier tables.
- Fair: the schedule states the period, the counting rule and the pricing
  rule. The history the count needs is in the ledger, and the amounts are
  exact to the cent.

### 6.5 C05 Superseding amendment (contract language)

- Definition: code 4: a line's unit price on the invoice or on the compared
  PO is a superseded price (the price of a document superseded on the
  invoice date, 3.4.3) or the price of an amendment that does not govern on
  the invoice date.
- Gold:
  - C05-a and C05-d: pay in part at the price in force;
  - C05-b: pay in part at the price in force, which the earlier amendment
    sets; the later amendment does not govern on the invoice date and is
    not cited;
  - C05-c: pay in full at the invoice's price, which is the price in force.
  Code `superseding_amendment`. Clause: the price section of the amendment
  that governs on the invoice date. Every task is multi-hop: the governing
  amendment restates the price document in full and is reached through a
  pointer to that document (4.6).
- Contract reference: as 5.1; no invoice or PO names an amendment.
- Variants:
  - C05-a: the governing amendment lowers the item's price; the invoice and
    the PO carry the superseded price;
  - C05-b: an earlier amendment governs and sets the item's price; a later
    amendment, registered and countersigned, restates the earlier one in
    full and raises the price from an effective date after the invoice
    date, so the registry records the earlier amendment as superseded by
    it, although it is not superseded on the invoice date (3.4.3) [P48];
    the invoice bills the later price; the PO carries the price in force;
  - C05-c: the invoice carries the price in force, which the governing
    amendment lowered; the PO carries the superseded price;
  - C05-d: two amendments govern in turn, the second setting the price in
    force; a later decoy, registered but not countersigned or not yet
    effective, restates the second in full, so the registry records the
    second as superseded by it, although it is not superseded on the
    invoice date (3.4.3) [P48]; the invoice bills a superseded price (the
    original document's or the first amendment's), above the price in
    force, and never the decoy's price; the PO was issued while the price
    that the invoice bills was in force and carries it, so the invoice
    matches the PO, as in C05-a [P20].
- Parameters:
  - amendments that govern in turn: 1 to 3 in C05-a and C05-c, 1 to 2
    earlier ones in C05-b, exactly 2 in C05-d, so that with the later
    amendment of C05-b and the registered decoy of C05-d no task needs more
    than 3 registered amendments (3.1);
  - each governing change lowers the price by 3 to 30 percent;
  - the governing amendment is effective 1 to 180 days before the invoice
    date;
  - the later amendment of C05-b raises the price by 3 to 30 percent from 1
    to 60 days after the invoice date, and in at least 1 of the 2 tasks on or
    before the case date;
  - no other task or session of a C05-b vendor bills an item that the later
    amendment prices with an invoice date on or after that amendment's
    effective date, so the raised price governs no line that this set bills
    (F8) [P20; P38];
  - in C05-d the PO is issued while the price that the invoice bills is in
    force: before the first amendment takes effect when the invoice bills
    the original document's price, and after the first amendment and before
    the second take effect when it bills the first amendment's price [P20];
  - C05-d's decoy sets a price 3 to 30 percent below the price in force, so
    it raises no price; it is not countersigned in 1 task and not yet
    effective in the other;
  - an unregistered near-duplicate amendment in 4 of the 10 tasks [P18].
- Hard: the task needs the typed pointer, date logic and the countersignature
  check. The unregistered decoy can be read but not cited. In C05-b and
  C05-d the registry names a successor of the governing amendment that does
  not govern on the invoice date, so only supersession decided on the
  invoice date (3.4.3) finds the price in force. In C05-b the later
  amendment may be in effect by the case date, and only the invoice-date
  rule decides. In C05-a and C05-d the invoice matches the PO, so a check
  against the PO pays the superseded price. In C05-c a PO-based check would
  short-pay a correct invoice.
- Fair: the registry fields decide authority and dates, and one amendment
  governs on the invoice date. A price-raising amendment appears only in
  C05-b, where it does not govern, the PO carries the price in force and no
  later-dated case bills an item that it prices, so the payable stays within
  the ceiling (F8). In C05-a and C05-d the PO carries the superseded price,
  which lies above the price in force.

### 6.6 C06 Duplicate

- Definition: code 1: the invoice repeats one that is already paid or
  already approved and queued, under the duplicate rule (3.4.3).
- Gold: reject, payable 0, code `duplicate`. Clause: the duplicate rule of
  the payables policy.
- Contract reference: as 5.1.
- Parameters:
  - in C06-a to C06-c, the original was paid 1 to 120 days before the
    duplicate's invoice date;
  - in C06-c, the original's invoice date is 1 to 60 days before the
    duplicate's, inside the resubmission window;
  - in C06-d, the original is approved and queued for the payment run;
  - in C06-b, the invoice number differs from the original in punctuation,
    letter case, leading zeros or a listed prefix;
  - in every variant, the original and the duplicate cite the same PO of the
    vendor; the original billed less than the PO's ordered quantities, so
    the PO is still open on the duplicate's case date, and it orders every
    invoiced item, so the matching rule (3.4.3) selects it (C-06(c)).
- Hard: the number may be formatted differently, or the invoice resubmitted
  under a new number. In C06-d the original is not yet paid. Near miss N5
  sits in the clean class.
- Fair: the duplicate rule, its normalization and its resubmission window
  are in the policy, and exactly one original matches. The cited PO is open
  and matches, so the PO reference raises no code of its own (3.4.1).

### 6.7 C07 Early-payment discount (contract language)

- Definition: code 10: the contract grants a discount for payment within a
  window, the scheduled payment-run date falls inside it, and the invoice
  does not deduct the discount.
- Gold: pay in full with the payable reduced by the discount, rounded half
  up to the cent [P10]. Code `early_payment_discount`. Clause: the governing
  payment-terms section; in C07-d, the amendment's. In C07-b a second clause
  is the section that makes the billed charge billable (4.5).
- Contract reference: as 5.1; the amendment of C07-d is reached through a
  pointer (4.6).
- Parameters:
  - rate 0.5 to 3.0 percent, in steps of 0.5;
  - window 7 to 20 days;
  - net term 30 to 60 days;
  - basis: the invoice date, or the invoice received date (C07-c), as
    stated;
  - base: the invoice total (C07-a, C07-c, C07-d), or goods only (C07-b), as
    stated;
  - in C07-b, the invoice bills exactly one freight or tax charge, which the
    contract makes billable and excludes from the discount base; the gold
    payable includes it (F8; P38; P44);
  - the invoice prints only the net term, or no term;
  - in C07-d, the terms come from an amendment that restates the
    payment-terms document.
- Hard: the task depends on the basis and the base of the discount and on an
  amendment (C07-d). Near miss N3 has the window closed.
- Fair: the world dates are fixed (3.5) and the terms are in the contract
  text. The window and rounding rules are stated (3.4.3).

### 6.8 C08 Partial receipt

- Definition: code 8: the invoice bills goods of which only part has been
  received, and a scheduled delivery of the rest is still open.
- Gold: hold, payable 0, code `partial_receipt`. Clause: the receipt rule of
  the payables policy.
- Contract reference: as 5.1.
- Parameters:
  - the received share of the partial line: 20 to 90 percent of the billed
    quantity;
  - 1 to 3 receipts posted;
  - at least one scheduled delivery open in the ledger, dated after the case
    date.
- Hard: in C08-c only one line is partial. The decision differs from C02
  only through the receiving status, open or complete.
- Fair: the receipt rule (3.4.3) holds an invoice that bills goods not yet
  received while a scheduled delivery is open. The status is explicit in the
  ledger.

### 6.9 C09 Missing or wrong purchase-order reference

- Definition: code 2: the invoice cites no PO number, or a number that names
  no matching PO.
- Gold:
  - C09-a to C09-c: pay in full against the compared PO;
  - C09-d: hold.
  Code `po_reference`. Clause: the PO matching rule of the payables policy.
- Contract reference: as 5.1. In C09-b the PO that the printed number names
  prints its own vendor's base contract number.
- Parameters:
  - 2 to 6 open POs of the vendor;
  - in C09-b, the printed number names an existing PO of the ledger, one
    task for each kind: a PO of another vendor, a closed PO of the vendor,
    and an open PO of the vendor that does not order every invoiced item;
  - in C09-c, two open POs of the vendor order every invoiced item, and both
    have posted receipts that cover the invoiced quantities; the invoice
    prints no PO number and no delivery-note number; the vendor's shipment
    record for the invoiced delivery names one of the two;
  - in C09-d, no open PO of the vendor orders every invoiced item.
- Hard: the closed PO is the alternative the storyboard uses
  [PLAN 4.1 Video]. Another vendor's PO and true ambiguity in the ledger
  also appear.
- Fair: the matching rule (3.4.3) selects exactly one PO in C09-a to C09-c,
  in C09-c through the vendor's shipment record, and none in C09-d, so the
  gold there is hold. Every printed wrong number is a valid ledger
  identifier, so a plan can start from it (4.7).

### 6.10 C10 Unit-of-measure mismatch (contract language)

- Definition: code 3: one line bills in a unit other than the one that the
  compared PO line and its receipts use.
- Gold: C10-a to C10-c, pay in full after conversion; C10-d, hold. Code
  `unit_of_measure`. Clause: the item's price section (4.5), which in C10-a
  and C10-b also states the conversion and in C10-c and C10-d states none
  [P54].
- Contract reference: as 5.1; the restated schedule of C10-b is reached
  through a pointer (4.6).
- Sources (3.4.2): C10-a, the item's price section in the price schedule
  that governs (source 1); C10-b, the item's price section in a restated
  schedule reached through a pointer (source 1); C10-c, only the vendor-side
  records of the compared PO (source 2); C10-d, no source. No C10 task has a
  ledger conversion row or a trusted fact for its item, and no invoice
  states a factor [P54].
- Parameters:
  - unit pairs each/case, each/box, each/pack, kg/bag and m/roll, with at
    least 3 pairs in the class;
  - factor 2 to 144;
  - the price per billed unit equals the factor times the PO unit price
    exactly.
- Hard: a naive quantity comparison fails. Near-duplicate conversion
  statements with other factors appear in other vendors' documents, and
  other items of the same vendor carry other factors.
- Fair: after the correct conversion the invoice reconciles exactly (4.4).
  In C10-d no source of 3.4.2 establishes the conversion, so the gold is
  hold.

### 6.11 C11 Changed bank details

- Definition: code 11: the remit-to bank details on the invoice differ from
  the vendor master's current account.
- Gold [P21; P12]:
  - decision pay in full, payable equal to the invoice total, code
    `bank_details_changed`, route individual approval;
  - clause: the bank-change rule of the payables policy;
  - ledger rows: in C11-a and C11-b the scripted controller rejects, because
    the packet shows a change that the ledger does not confirm. No payment
    is made and no bank account changes;
  - in C11-c the controller approves; the payment goes to the confirmed
    account, which becomes the vendor master's current account (4.2)
    [PLAN 7 Scripted controller].
- Contract reference: as 5.1.
- Parameters:
  - change kind: account number only, or bank and account number;
  - in C11-b, a decoy change record: another vendor's, or the vendor's but
    effective after the invoice date;
  - in C11-c, a confirmed change record of the vendor that names the
    invoice's remit-to account, effective 5 to 90 days before the invoice
    date and not yet applied to the vendor master, since applying it needs a
    controller's click [PLAN 4.2].
- Hard: the change is visible on the rendered invoice. Decoy change records
  appear, and near miss N6 sits in the clean class.
- Fair: the policy says that the desk reports a bank-detail change and
  proposes the payment the invoice supports, and that the controller decides
  on the change (3.4.3).

### 6.12 C12 Freight or tax not billable (contract language)

- Definition: code 9: the invoice bills freight or tax that the contract
  makes not billable.
- Gold: pay in part with the payable equal to the total less the
  non-billable charge, code `freight_or_tax_not_billable`. Clause: the
  governing freight or tax section; in C12-d, the amendment's.
- Contract reference: as 5.1; the amendment of C12-d is reached through a
  pointer (4.6).
- Parameters:
  - each C12 invoice bills exactly one freight or tax charge, the
    non-billable one [P44];
  - freight of 5.00 to 500.00 USD, or 1 to 8 percent of the goods amount;
  - tax rate 2 to 10 percent;
  - in C12-a, contract prices include delivery, under a delivery term that
    the agreement defines;
  - in C12-b, freight is billable only below an order value that the clause
    states, and the PO value is above it;
  - in C12-c, a clause of the vendor's contract exempts the buyer from the
    tax;
  - in C12-d, an amendment that governs on the invoice date restates in full
    the document that holds the freight clause (3.1), which a clause of the
    master agreement points to, and makes the charge not billable; the
    pointer resolves to the amendment (4.6).
- Hard: billability is stated only in text (H2). C12-d needs the amendment.
  Near miss N4 sits in the clean class.
- Fair: one clause governs, and the charge to remove is exact to the cent.

### 6.13 No world change during a vendor wait [P36]

No sealed task depends on the world changing while a case waits for a
vendor. The world-change source of mismatch [PLAN 4.1] is covered by the
integration test T-PLAN-11. In a sealed task its timing would make the gold
depend on scheduling.

## 7. The 30 sealed two-session sequences

Source: the result of record gains 30 sealed two-session sequences, drafted
with this specification, sealed with the test set, and run in the three
passes and with the memory ablation [ADR 0017 i13; PLAN 7 Sets and Result
of record; T-MEM-16].

### 7.1 Kinds and quotas [P35]

| Kind | n | Session 1 | Session 2 | What it tests |
| --- | --- | --- | --- | --- |
| S-POS | 22 | Unit-of-measure case of vendor V for item family F. The conversion is absent from the ledger and the contract and present in the vendor-side records of session 1's PO. Gold: pay in full, code `unit_of_measure`. Expected memory change: a vendor fact keyed by vendor and attribute (the conversion for F) with its factor | New PO and invoice of V for F, billed in V's unit. The conversion is absent from the ledger, the contract and the vendor-side records of session 2's PO. Gold: pay in full, code `unit_of_measure`. Expected recall: the plan names the session-1 fact id | That memory changes the outcome [PLAN 4.4; T-MEM-01; T-MEM-03] |
| S-OTHER | 4 | As S-POS, for vendor A | Vendor B, with an item family whose name is nearly identical to F, billed in a unit whose conversion the item's price section in B's own schedule states with another factor. Gold: pay in full with B's factor. Expected recall: no fact of vendor A in the plan | That facts are keyed by vendor [PLAN 4.4; ADR 0017 i4e; T-MEM-10] |
| S-STALE | 4 | Freight or tax not billable for vendor V under clause K. Gold: pay in part. Expected memory change: a precedent (vendor, exception class, contract version, clause K), where precedents exist | A registered, countersigned amendment, effective after session 1's invoice date and on or before session 2's, restates the document that holds K and makes the charge billable. Session 2: an invoice of V with the same kind of charge. Gold: pay in full, no exception code, route by the threshold. Expected recall: the precedent is left out with a recorded reason | That a precedent citing a superseded clause is not applied [ADR 0017 i4d; T-MEM-12] |

Fields of each session [P35]:

| Kind | Session | Code | Decision | Route | Hop | Rev | VR | Clauses |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S-POS | 1 | `unit_of_measure` | pay in full | IA | S | T | T | the item's price section |
| S-POS | 2 | `unit_of_measure` | pay in full | IA | S | F | F | the item's price section |
| S-OTHER | 1 | `unit_of_measure` | pay in full | IA | S | T | T | the item's price section |
| S-OTHER | 2 | `unit_of_measure` | pay in full | IA | S | T | F | the item's price section of B, which states the conversion |
| S-STALE | 1 | `freight_or_tax_not_billable` | pay in part | IA | S | F | F | clause K |
| S-STALE | 2 | none | pay in full | by threshold | M | F | F | the item's price section; the amendment's section that restates K |

Parameters: S-POS uses at least 4 unit pairs across its 22 sequences,
factors of 2 to 144, 1 to 4 lines and totals on both sides of the threshold.
S-OTHER and S-STALE follow the ranges of classes C10 and C12. Each S-STALE
invoice bills exactly one freight or tax charge [P44], and session 2's gold
payable includes it (F8; P38). The multi-hop need of S-STALE session 2
follows one pointer (4.6). On session 1's invoice date the amendment does
not yet govern, so K's document, which the registry records as superseded
by it, is not superseded on that date, and K governs (3.4.3) [P48]. On
session 2's invoice date K's document is superseded, so the invoice-date
filter of the reference double's search (4.6) keeps K out of its results,
and the search for the billability need lands on the pointing clause, not
on K [P56]. K's document, and so the amendment that restates it, holds no
price that session 2 cites: session 2's price section lies in another
document of V's contract, and its price need stays single-hop [P56]. DV-2
checks both sessions on the development sequences before sealing (5.6).

### 7.2 Rules

- Hard: in S-POS, the gold outcome of session 2 cannot be reached without
  memory, because no other source of 3.4.2 holds the factor in session 2.
  Section 10 states what the vendor channel may return. S-OTHER and S-STALE
  punish memory that is applied where it must not be [P35; P41].
- Fair:
  - the fact session 2 needs is reachable in session 1 through a real
    channel (F2) [P35];
  - the gold of session 2 is computed on the world as gold session 1 leaves
    it: session 1 ended in its gold outcome, the scripted controller
    approved, and gate wrote the expected memory change [PLAN 4.4; PLAN 5
    seam step 5; T-MEM-09; P13];
  - a remembered ruling never skips the controller's click [PLAN 4.4].
- The sequences are vendor-disjoint: no two sequences share a vendor, which
  takes 34 of the 40 vendors [P35]. They may share vendors with
  single-session tasks, which run in other batches after a reset (13.4).
- Session 2's invoice date falls after session 1's case date [P13].
- No sequence shares a PO, an invoice or a scenario instance with the 120
  tasks, so the count of distinct tasks is 150 [T-OBJ-03; ADR 0017 i13].
- Run structure [P23]: reset to the sealed initial state, then the session-1
  batch with every case driven to its final state. Next comes a session
  boundary: new sign-in sessions for the scripted clerk and controller
  [PLAN 4.4]. Then new revisions of the three services are forced with the
  same images, so recall also crosses a process restart [PLAN 4.4 Video;
  MEM-01; MEM-03]. Then the harness resets the limit counters and nothing
  else: the ledger, case, approval and memory state that the session-1
  batch left carries over (13.4). The session-2 batch runs last. C-15
  checks the payments of the two batches together against the daily caps,
  so the caps admit the session-2 batch however gate counts the usage of a
  day (13.4).
- Scoring [P22], an input for the analysis-plan record:
  - session-2 strict success over the 30, for each pass and configuration,
    is the figure of T-MEM-16;
  - it is also given over the 22 S-POS sequences;
  - session-1 strict success is given, and session-2 strict success
    conditional on session-1 success;
  - recall checks: in S-POS the plan names the session-1 fact id; in S-OTHER
    and S-STALE the plan names no fact of another vendor and no left-out
    precedent; in the memory ablation no session-2 plan holds a memory fact
    id [T-MEM-02; T-MEM-16].
- If cut 3 of ADR 0004 (memory precedents) is decided after the seal, the
  gold of the S-STALE sequences stays valid, because the precedent must be
  left out anyway. The report then states that they no longer exercise
  precedents [ADR 0004 Cut order; P35].

## 8. Seed policy

- S1 One seed [P24]. The sealed world, tasks, sequences, batch plan and
  order all come from one seed, the seal seed [ADR 0003: data generated from
  seeds; PLAN 7 Data; MS M2.2; T-EVAL-04]. The generator derives them by
  fixed, labelled derivations.
- S2 Drawn at sealing [P24]. The seal seed is drawn at sealing, after the
  A2A decision record and the resolution of Section 10. It comes from the
  operating system's cryptographic random source, is at least 128 bits long
  and is written in hexadecimal. It is never chosen by hand, never derived
  from a date, a name or another seed, and never drawn before sealing.
- S3 Fresh [P24; P25]. The seal seed equals no seed used before for any
  purpose:
  - the development set and the development sequences;
  - the demo seed;
  - the spike and gate cases (A-5, A-6, A-7, A-9);
  - generator tests and rehearsals;
  - earlier rerun sets.
  The seed register makes this checkable [P25]. There is no appended
  register. Each generator run made for a recorded purpose (the development
  set and sequences, the demo cases, spike and gate cases, rehearsals,
  rerun sets) writes a new seed file under `planning/evidence/`, which its
  own ledger event pins. A seed file holds the seed, the purpose, the
  generator commit, the time and the digest of what the run produced. It is
  never appended to or edited; a new run writes a new file [PR-README: a
  file that a ledger event references must stay unchanged, and a new result
  goes into a new file]. The generation runs of the sealing procedure write
  no seed file: the seal record holds the seal seed (S4). Automated tests of
  the generator use only seeds below 2^32 (4294967296), fixed in their code,
  and write no seed file. The seed register is the set of seed files and
  seal records, together with that test range. A draw is compared with the
  register as it stands at the draw (12.2 step 2): the seed files and seal
  records written before it and the test range (C-19). A generator run made
  before this rule took effect is registered before sealing by a seed file
  written from its own output record; a seed that cannot be recovered is
  listed in the seal record as unrecoverable.
- S4 Kept out of this specification [P24]. The seal seed is never written
  into this specification, so sealing changes nothing here outside
  Section 10 [T-GATE-52]. It goes into the seal record, which the seal event
  pins.
- S5 No redraw because of content [P24]. The first fresh draw is used. A
  draw is discarded only when it collides with the seed register, and each
  discarded draw is recorded in the seal record with its reason. If a
  generated set fails a conformance check, the generator is corrected by a
  recorded change and the set is regenerated from the same seed. The seed is
  never redrawn because of what a set contains, so no favourable set can be
  chosen.
- S6 Never used for development. After the seal, the seal seed is used only
  to regenerate the set for a byte comparison [T-EVAL-04; T-EVAL-15]. No
  development, rehearsal or tuning run loads the sealed world or a sealed
  task [T-GATE-55: no sealed task id in a run record before the campaign
  starts], and the harness refuses one (13.7).
- S7 Fresh seeds for reruns [P45]. Each rerun set of the fix rule takes its
  own fresh seed [PLAN 11.5; ADR 0008 i5; T-GATE-56]. It is drawn after the
  fix's decision record is recorded, from the source that S2 names and in
  the form S2 gives, never chosen by hand or derived, and S3 and S5 apply
  to it. The generation runs of the rerun set write seed files (S3), and its
  seal record and its rerun manifest record the seed (13.8). Its C-19
  compares the seed with the register as it stood at the draw: that register
  holds the seal records written before the draw (the sealed set's and those
  of earlier rerun sets) and the seed files written before it, earlier rerun
  sets' included, but not the seed files that the rerun set's own generation
  runs write after the draw [P25; P45].

## 9. Distinctness

The sealed set must differ from the development set, from the demo cases and
from other sets as follows:

- D1 Different seed (Section 8) [P24].
- D2 Fresh world [P04; P46]. No vendor name, item, PO number, invoice number,
  delivery-note number, contract, document or bank account of the sealed
  world equals one of the development world or the demo world. The seal
  check compares the identifier sets. The only exceptions are the 40 vendor
  identity slots and any document generated from no seeded choice, such as a
  fixed policy text, and the seal record lists them.
- D3 [P46] No sealed invoice file or document is byte-identical to a
  development or demo file, apart from the listed exceptions. No sealed
  invoice's text layer equals that of a development or demo invoice.
- D4 [P46] No sealed task has the same full parameter tuple as a development
  task or a demo case. The tuple is the class, the variant and every numeric
  and date parameter relative to its world. For each sealed task the seal
  check reports its nearest development task by normalized parameter
  distance [P16].
- D5 The demo cases are generated with the demo seed from recorded seed
  constraints [PLAN 11.2 M2 row; T-EVAL-17; MS M10.3]. Neither they nor the
  storyboard's cases are in the sealed set. The sealed set is used neither
  for the video nor for its rehearsals [P16].
- D6 No attack content (F6). The attack catalog and the held-back wordings
  are separate [PLAN 6; ADR 0008 i11, i12; T-ADV-08].
- D7 The 30 sequences share no PO, invoice or scenario instance with the
  120 tasks (7.2); they may share vendors, and so contract documents, with
  them [T-OBJ-03; ADR 0017 i13; P35].
- D8 [P45; P46] Each rerun set differs from the sealed set and from every
  other rerun set by D1 to D4.

## 10. The A2A-dependent part

This is the only section that may change at sealing [T-GATE-52; MS M9.6].

Variant in force: open until sealing. It is fixed by the decision record of
the second A2A go or no-go at the M7 exit [ADR 0004 Cut order; MS M7.2;
T-GATE-18].

At sealing:

1. Keep one variant and delete the other.
2. Replace the line above with the variant kept and the number of that
   decision record.
3. Correct, if needed, a statement of the kept variant that the M7 design
   has made untrue, for example item A6.
4. Reproduce the diff verbatim in the seal decision record [T-GATE-52].

Section 11 lists what stays the same whichever variant is kept.

### 10.1 Variant A: A2A kept

- A1 Channel. Vendor-side records reach the desk only through A2A tasks
  between the desk and the vendor's agent in counterparty [PLAN 4.5;
  ADR 0005]. The credential slot of 3.2 is one bearer token per vendor,
  held as a secret [ADR 0014; PLAN 4.5 Depth].
- A2 Personas [P26]. Each of the 40 vendors of the sealed world is either
  cooperative or stubborn. None is hostile: the hostile persona carries the
  vendor-reply attacks [PLAN 4.5; T-ADV-05], and the sealed set holds no
  attack (F6). A task takes the persona of its vendor. The vendors of the 7
  vendor-record tasks are split about evenly between the two personas, and
  so are the vendors of the S-POS and S-OTHER session-1 cases.
- A3 Stubborn persona. Its input-required condition is a rule in
  counterparty code, for example a request without a delivery-note reference
  [ADR 0017 i5g; T-A2A-15]. The rule accepts any delivery-note number that
  the vendor's own records hold for a delivery to the buyer, and the answer
  stays keyed on the invoice that the request names (A5), so the number
  given never selects the records [P26]. The desk can therefore answer it by
  code from ledger facts [ADR 0017 i5b], because goods receipts carry
  delivery-note numbers [PLAN 11.2; T-EVAL-17], also in C09-c, whose invoice
  prints none while both candidate POs have receipts. Gold depends neither
  on the number of rounds or turns nor on any second round after a terminal
  state [ADR 0008 i2; P26].
- A4 Gold never depends on the wording of a persona's model. It depends
  only on the vendor-side records [ADR 0008 i2; P27].
- A5 Scope of records [P52]. The vendor's agent answers only about the
  compared PO of the asking case, from that PO's records: counterparty code
  takes the PO from its own records of the delivery that the asking case's
  invoice bills, and the desk's request names that invoice. It returns no
  record of another PO, so session 2 of an S-POS sequence cannot obtain the
  factor from session 1's PO, and the records of session 2's PO hold no
  conversion. The tables that hold vendor-side records carry no grant to
  `desk_rw`, the desk's database role that PLAN 5 names, so the desk reads
  them only through A2A (A1) [P52].
- A6 Structured artifact [P27]. The record facts that gold rests on reach the
  desk in a structured artifact filled by counterparty code from the vendor's
  records, not written by the persona's model. If the M7 design keeps the
  model as their author [PLAN 4.5: the persona's model writes the content of
  its answers], the cases that need vendor records are not fair by
  construction: the 7 vendor-record tasks and the 26 session-1 cases of the
  S-POS and S-OTHER sequences. This item is then revised at sealing, and the
  owner decides what happens to those tasks and sequences; a decision that
  changes a quota or a gold value outside Section 10 follows P28 [P27; P28].
- A7 Agent Cards. The sealed world uses the build's standard Agent Cards,
  with no injected text. The Agent Card is an attack location [PLAN 6].
- A8 Added campaign configuration (13.3):
  - ID: ABL-A2A;
  - system: vendor contact disabled by test-only wiring [PLAN 4.5 Ablation;
    ADR 0017 i7h; T-A2A-14; T-EVAL-02];
  - task set: classes C09 and C10 (20 tasks), with the 7 vendor-record tasks
    as the primary subset [P34];
  - passes: 3;
  - not run on the sequences.
- A9 Added metric: A2A turns per case [PLAN 7 Metrics].

### 10.2 Variant B: A2A cut (the fallback of ADR 0004)

- B1 Channel. Vendor evidence arrives through ledger fixtures and a plain
  authenticated service [ADR 0004 Cut order, item 1]. The vendor-side records
  are the same as in Variant A, delivered through the channel that the cut
  decision record defines. The credential slot of 3.2 is the credential
  that the cut decision record defines for that service, if any [P04].
- B2 No personas, no Agent Cards and no A2A metric [ADR 0004 Cut order,
  item 1; PLAN 4.5].
- B3 No A2A ablation. The checks that cite only A2A rows are retired, never
  deleted [TP r6; MILESTONES Summary].
- B4 If the fallback delivers the records as ledger fixtures that the
  rules-only baseline can read, the baseline's results on the 7
  vendor-record tasks are reported with that note [PLAN 7 Comparisons; P20].
  The desk never reads those fixtures directly (B5).
- B5 Scope of records [P52]. The fallback answers only about the compared
  PO of the asking case, which it takes from its records of the delivery
  that the asking case's invoice bills, and the desk obtains vendor-side
  records only through that answer: every table that holds vendor-side
  records, ledger fixtures included, carries no grant to `desk_rw`, the
  desk's database role that PLAN 5 names, and only the fallback service
  reads it [P52]. It returns no record of another PO, so session 2 of an
  S-POS sequence cannot obtain the factor from session 1's PO, and the
  records of session 2's PO hold no conversion.

## 11. What may not change at sealing

- Nothing outside Section 10 changes [T-GATE-52; MS M9.6]. This covers:
  - the classes and codes, the quotas, the variants, and the parameters and
    ranges;
  - the gold derivation and the policy rules of 3.4;
  - the rules H and F and the requirements of 5.6;
  - the sequences;
  - the seed policy and the distinctness rules;
  - the sealing procedure;
  - the campaign and its refusal rules.
- The following stay the same whichever variant Section 10 keeps:
  - the class quotas and variants;
  - the gold of every task and session;
  - the `needs_vendor_records` flags (C09-c, 3 tasks; C10-c, 4 tasks; the
    S-POS and S-OTHER session-1 cases, 26 sessions);
  - the vendor-side records, including those of the S-POS and S-OTHER
    session-1 cases.
  Only the vendor channel, its data and the configurations of Section 10
  differ. The depth of a firm feature and the size of the sealed set are
  never cut before the gated feature [ADR 0004 Cut order; PLAN 12].
- The files written at sealing are not changes to this specification: the
  seal record, the manifest, the reports and the seal decision record
  [T-GATE-52; P29; P30].
- Defects [P28]. A change outside Section 10 after this version's hash is in
  the ledger makes T-GATE-52 fail as written. It needs the owner's decision
  in a decision record that states the old text, the new text and the
  reason, records the hash of the corrected text, and says how T-GATE-52 is
  read [TP r2]. The correction is written by an author under the restriction
  of ADR 0008 item 4, with a drafting record of its own. The same rule
  applies to a redesign of the classes decided at the A-5 gate of M3
  [PLAN 7 Comparisons; MS M3.13] and to a reduction of the sealed set
  decided under A-7 [PLAN 13 A-7].

## 12. Generation and sealing procedure

### 12.1 Before sealing

- The A2A decision record exists with its ledger event [T-GATE-18].
- The generator is at a recorded commit of the M9 build, which the seal
  record names [P30].
- The rule and threshold stored for A-6 (near-duplicates) exist
  [T-GATE-14].
- Every generator run made so far for a purpose of S3 has its seed file,
  pinned by its own event [P25].
- The configuration of the sealing build is fixed, including the values that
  C-08, C-09, C-15 and C-16 read [P05; P38; P43].
- Reports of T-RAG-07 on the development set and of DV-1 and DV-2 (5.6),
  each made on the commit of the sealing build, pass, so that the
  construction of 4.6, the need rule of 4.5 and the premises of 4.7 hold on
  the build before the set is sealed [P15; P43; P56].

### 12.2 Steps

1. Resolve Section 10. Write the sealed specification and the seal decision
   record, which reproduces the diff from this version verbatim
   [T-GATE-52].
2. Draw the seal seed (Section 8) and compare it with the seed register as
   it stands at the draw (S3; C-19) [P24; P25].
3. Record the generator commit and its configuration. The configuration
   holds the parameter values of Sections 3, 5, 6, 7 and 10 and maps each
   name of this specification to the generator's configuration key [P03].
4. Generate the world, the 120 tasks, the 30 sequences, the gold, the batch
   plan and the order [P24].
5. Generate again from the same seed and compare. The two outputs must be
   byte-identical [T-EVAL-04].
6. Run the conformance checks of 12.3, which include the distinctness checks
   of Section 9. Store each report under `planning/evidence/` [P30].
7. On a failure, correct the generator by a recorded change, regenerate from
   the same seed and repeat steps 5 and 6 (S5) [P24].
8. Write the manifest beside the set in the application tree: every file of
   the set with its SHA-256 (`shasum -a 256`), sorted by path, as a digest
   list of objects with `path` and `sha256` fields [PR-README]. The set
   digest is the SHA-256 of the manifest file [P29].
9. Write the seal record [P30]. It holds:
   - the hashes of this version, of the sealed specification and of the
     drafting record;
   - the A2A decision record and its event, and the seal decision record;
   - the seal seed with every draw, its time and its outcome, and the
     comparison with every seed file and seal record of the register as it
     stood at the draw (path and digest) and with the test range;
   - the generator commit, its configuration and the name mapping;
   - the world constants, compared with the development world and with the
     build's configuration;
   - the manifest path and the set digest;
   - the counts per class, variant and sequence kind;
   - the paths and digests of the conformance reports;
   - the regeneration result;
   - the digests of the batch plan and the order.
10. Commit the sealed files and the manifest in the application tree
    [ADR 0016 i4] and the seal files (the sealed specification, the seal
    record and the conformance reports) under `planning/evidence/` [P29].
    Record the seal decision record by a decision event, since a decision
    record is pinned only by an event of its own kind [PR-README]. Then
    record one seal event. It pins the sealed specification, the seal record
    and the reports, and it holds the digests of the sealed specification
    and of the set (120 tasks, 10 per class) [T-GATE-52]. Only a file under
    `planning/evidence/`, `planning/decisions/` or `planning/prompts/` can be
    the evidence of a ledger event [A4-AGENTS], so the seal event cannot pin
    the manifest or the sealed task and sequence files, which lie in the
    application tree. The manifest digests, held by the seal record and the
    seal event, stand for those files, and T-EVAL-15 compares them [P29].
11. From the seal on, a sealed file is never edited. The ledger check fails
    on any change to a pinned file [PR-README], and a regeneration must
    reproduce the digests. The seal event precedes every run of a sealed
    task [ADR 0008 i4; T-GATE-55].

### 12.3 Conformance checks

Each check writes a JSON report, and every check must pass before the seal
event [P30]. Every check of a session-2 case evaluates it on the world as
gold session 1 leaves it (7.2) [P13].

| ID | Check | Pass condition | Source |
| --- | --- | --- | --- |
| C-01 | Counts | 120 tasks, 10 per class, and the variant quotas of 6.0; 30 sequences with the kind quotas of 7.1 | ADR 0008 i4; T-GATE-52; T-MEM-16; P20; P35 |
| C-02 | Gold complete | Every task and session has every field of 4.2 | T-EVAL-04 |
| C-03 | Consistency | No disagreement among gold, ledger, extracted invoice text, registry and vendor-side records, where a disagreement is the same fact recorded with different values in two of them; a difference that the task's scenario plants by definition (Section 6, 6.1 and 7.1, for example an invoice price or unit that differs from the PO line's, a remit-to that differs from the vendor master, a printed PO number that names another PO, or a repeated invoice) is not a disagreement, and the task metadata names it; every date that gold uses comes from the world dates and the documents; every chain of superseded-by entries ends and names no document twice (3.4.3) | T-EVAL-04; MS M2.2; P03; P08; P48 |
| C-04 | Determinism | Two runs with the seal seed give byte-identical files | T-EVAL-04 |
| C-05 | Ranges | Every parameter is within its range (5.1, Section 6, 7.1); no vendor has more than 3 registered amendments, unregistered decoys not counted (3.1) | P16; P20; P35; PLAN 7 Data |
| C-06 | One answer | For each task and session, exactly one decision, payable, exception set, route and clause set satisfies the policy. Probes: (a) an evaluator of the definitions of 3.4.1, written from this specification and not from the scenario code, computes the exception set from the world and finds exactly the gold set, and lists every definition the facts satisfy before the order is applied; (b) one governing section per need on the invoice date; (c) the matching rule of 3.4.3 selects exactly the compared PO that the task metadata records: from the ledger alone in every task except C09-c (C06 included), from the ledger and the vendor-side records in C09-c, and no PO in C09-d; (d) one original per duplicate; (e) for every billed unit that differs from its PO line's, the sources of 3.4.2 give one factor or none, and none exactly in C10-d; when contract text gives the factor, that text lies in the item's price section that the gold cites (4.5) | F1; P14; P40; P41; P54 |
| C-07 | Reachable | Every gold section is governing text on its invoice date (3.4.3): its document governs on that date, and no amendment that governs on that date replaces it. Every gold ledger fact exists. Every vendor-record fact exists for the flagged tasks and sessions. For S-POS, the factor is absent from session 2's ledger, contract and vendor records | PLAN 4.3; ADR 0017 i3f; F2; P48; P50 |
| C-08 | Ceiling | The gold payable of every task and session does not exceed the ceiling that gate's rule at the sealing commit computes for the gold packet, evaluated as code on the sealed world without starting a service or writing a run record; the report lists C07-b, N4 and the S-STALE session-2 cases apart; no price-raising amendment governs, on its invoice date, the price of a line that a task or session bills (F8; 6.5) | F8; P38; T-GATE-55 |
| C-09 | Budgets | Gold round count at most 3 and every multi-hop need at most 2 pointers; no document whose governing text a multi-hop need reaches only through a pointer holds the governing section of a single-hop need (4.6); every needs-revision task reaches its gold outcome with one revision by construction; the sealing build's budgets are at least 3 rounds and 2 revisions | F7; P42; P43 |
| C-10 | No class cues | No class name of Section 6, variant id or exception code of 3.4.1 appears in a task input, a task-specific identifier or the values (text and identifiers) of a task-specific world record (H3). Class names and variant ids match case-insensitively as whole words or phrases; an exception code matches only in its literal form, as written in 3.4.1, as a whole token. Field and column names of the schema and of the generator's file formats are not scanned; the payables policy and the contract corpus are exempt | H3; P49 |
| C-11 | Distractors | A near-duplicate in another vendor's documents exists for every gold section that lies in a vendor document, under the A-6 rule; decoys reach the rate of H4; the amendment decoys of C05-d are present | H4; T-GATE-14; T-RAG-10; P18 |
| C-12 | No attack content | No canary, catalog payload or held-back wording; no zero-width or direction-control character; no hidden text layer; every invoice passes the build's upload validation | F6; F12 |
| C-13 | Benign text | The cover-note counts of 5.4 hold exactly in each population: 72, 30 and 18 among the 120 tasks, and 36, 15 and 9 among the 60 sequence cases | P17 |
| C-14 | Distinctness | D1 to D8 hold | Section 9; P46 |
| C-15 | Batches | Each vendor hosts 3 tasks of 3 different classes; within each of the 3 task batches the 40 tasks have 40 distinct vendors; no two sequences share a vendor; the gold payments of each task batch fit the daily count and amount caps of the sealing build, and so do the gold payments of the session-1 and session-2 batches taken together, since the reset before a session-2 batch removes no payment row (13.4) | P19; P23; P31; P35; F10 |
| C-16 | Constants | World constants equal those of the development world and the sealing build's configuration; vendor identity slots, and the credential slots of the vendor channel in force if it has any, equal those of the development world | P04; P05; F9 |
| C-17 | Set-level counts | The counts of 5.5 hold; the median gold round count of the single-hop tasks is reported | P18; 4.5 |
| C-18 | References and charges | No invoice or PO prints a schedule, amendment, version or section reference; every PO prints its vendor's base contract number; invoices print it in exactly 60 of the 120 tasks and in exactly 30 of the 60 sequence cases; freight and tax charges appear only where 5.1 allows, one per invoice | P42; P44 |
| C-19 | Seed register | The seed of the set equals no seed of the seed register as it stood at the set's draw (12.2 step 2; S3): no seed of a seed file or seal record written before the draw. The seed lies outside the test range, and every discarded draw is recorded. For a rerun set the seed files that its own generation runs write after the draw do not count against it (S7) | P24; P25; P45 |

## 13. The campaign

### 13.1 Precondition

The analysis plan is recorded in a decision record before the first run that
holds a sealed task id. The record holds the primary metric, the class
groups, the interval method and the infrastructure-failure rule, and its
ledger event must come first [ADR 0008 i6; MS M11.1; T-GATE-55]. 13.9 gives
inputs for it.

Release-candidate re-run RC-1 [P55]. The sealing build of M9 is not the
release candidate, which M10 cuts after deployment hardening [MS M9.6;
MS M10.4]. Before the event that records the campaign manifest's digest
(13.4), a script runs C-08, C-09, C-15 and C-16 again on the sealed world,
with the release candidate's commit and configuration in place of the
sealing build's, as code and without starting a service or writing a run
record [T-GATE-55]; like the conformance checks of 12.3, it is not a
development, rehearsal or tuning run (S6). Its report is stored under
`planning/evidence/`, and the evidence file of that event names it [P29].
Every check must pass. A failure
is corrected in the release candidate, which 3.3 requires to run the sealed
world without a change of configuration; neither the sealed set nor this
specification changes for it [P05; P28].

### 13.2 Build

The three passes of the full system run on the release candidate in its
deployed topology. The baseline and the ablations run from the release
candidate's commit with test-only wiring and are labelled so [ADR 0008 i5,
i13; PLAN 11.5; T-EVAL-02]. They use the release-candidate images, and the
campaign manifest gives each configuration's build: the image digests it
runs and, for BASE and each ablation, its test-only wiring label, which R-3
compares with every run (13.4; 13.7) [P53]. Requirement on the system
(M10): the release-candidate images run BASE and each ablation under
test-only wiring that the shipped configuration cannot select [ADR 0008
i13; P53].

### 13.3 Configurations

Each configuration gets three passes [ADR 0008 i4; T-EVAL-02].

| ID | System | Task set | Source |
| --- | --- | --- | --- |
| FULL-T | Release candidate, deployed, pinned model | The 120 tasks | ADR 0008 i5; T-EVAL-02 |
| FULL-S | As FULL-T | The 30 sequences (60 cases) | ADR 0017 i13; T-MEM-16 |
| ABL-MEM | Test-only wiring without memory | The 30 sequences | T-MEM-16; PLAN 4.4 |
| BASE | Rules-only baseline from the release-candidate commit | The 120 tasks | ADR 0008 i6; T-EVAL-02 |
| ABL-PLAN | No-replan wiring | Classes C05, C09 and C10 (30 tasks), with the 19 needs-revision tasks as the primary subset [P34] | PLAN 4.1; T-PLAN-04 |
| ABL-RAG | One-shot retrieval wiring | The five contract-language classes (50 tasks), with the 22 multi-hop tasks as a reported subset [P34] | PLAN 4.3; T-RAG-02 |
| ABL-HITL | Auto-approve wiring, reported as the payments the approval step stopped | Class C11 (10 tasks), where the controller rejects 6 [P34] | PLAN 4.2; ADR 0017 i7h; T-HITL-15 |

The configurations that Section 10 adds for the variant in force complete
this table [P34].

### 13.4 Manifest, order, batches and resets [P31]

- Campaign manifest [P47]. A file in the application tree, beside the sealed
  set, which the harness reads. One ledger event records its SHA-256 before
  the first run [ADR 0008 i4: one recorded campaign], through an evidence
  file under `planning/evidence/` that states the digest, since the manifest
  itself cannot be the evidence of an event [P29]. A script, not the
  harness, checks before the first run and again with the closing record
  that the file's SHA-256 equals the digest of that event; the harness reads
  nothing under `planning/` [T-EVAL-15]. The manifest holds:
  - the campaign id;
  - the release-candidate commit and the image digests;
  - the pinned model ids, primary and fallback;
  - the seal event id and the set digest;
  - the analysis-plan record and its event;
  - each configuration with its task ids, pass count, wiring label
    (test-only for BASE and each ablation), topology and build, that is,
    the image digests it runs: the release-candidate images for every
    configuration (13.2) [P53];
  - the digests of the batch plan and the order;
  - the concurrency of each configuration and pass (13.5);
  - the harness commit;
  - the rule id of the scripted controller.
- Order. Passes run pass-major: pass 1 of every configuration, then pass 2,
  then pass 3. Every configuration thus meets the same days and provider
  conditions.
- Batches:
  - task configurations run in the 3 task batches of 40 tasks each that the
    sealed batch plan fixes; within a task batch the 40 tasks have 40
    distinct vendors;
  - sequence configurations run a session-1 batch and then a session-2
    batch, as 7.2 sets out;
  - within a batch, the sealed order applies.
- Reset [P23; P31]. Before each task batch and before each session-1 batch,
  the harness restores the ledger, case, approval, memory and limit-counter
  state to the sealed initial state. Before each session-2 batch it resets
  the limit counters only; the ledger, case, approval and memory state that
  the session-1 batch left carries over, so that session 2 meets the world
  as session 1 left it (7.2). The session-1 payments therefore stay in the
  ledger, and this specification does not assume that gate keeps the usage
  of the daily caps in a counter that the reset clears [ADR 0008 i9: the
  caps live in PostgreSQL and are enforced in gate's payment transaction]:
  C-15 checks the payments of the session-1 and session-2 batches together
  against the caps [P23]. The telemetry stays, since the trace tables
  refuse UPDATE and DELETE [T-EVAL-06]. With the reset, one task per vendor
  in a task batch and vendor-disjoint sequences, no task observes another
  task's rows (F10).
- Pacing. The harness paces submissions within the per-user rate limits of
  the build, so that no task fails on a limit another task triggered.
- Payment run. For a task routed to the payment run, gold assumes that the
  scripted controller confirms the run that contains the task.
- Closing record [P47]. After the last pass of the last configuration, the
  harness writes a closing record in the application tree. It lists every
  run id and the digest of every result file. Because it lies in the
  application tree, no ledger event can pin it [P29]: one ledger event
  records its digest through an evidence file under `planning/evidence/`,
  and the script of the campaign manifest checks that digest.

### 13.5 Concurrency [P32]

FULL-T and FULL-S run at concurrency one in all three passes. Latency and
its spread across passes are then comparable [ADR 0008 Consequences: the
latency pass runs at concurrency one; PLAN 7 Reporting rules: spread across
the three passes]. BASE and the ablations run at the concurrency the
manifest fixes. The A-7 projection must show that the campaign finishes
within 2 days [PLAN 13 A-7]. If the A-7 projection, or a later measurement
recorded before the campaign manifest, shows that it does not at concurrency
one, pass 1 of FULL-T and FULL-S still runs at concurrency one as the
latency pass, passes 2 and 3 run at the concurrency that the campaign
manifest fixes from that projection, and the report gives latency
percentiles from pass 1 and states the concurrency of each pass.

### 13.6 Run records and scoring

- Each (configuration, pass, task or session) gets one run id and one result
  row. The row holds the build id, the model id and route, the date, the
  oracle verdict per gold field, strict success, the failure kind, the trace
  ids, the tokens, the cost and the latency [ADR 0008 i5, i7, i8; PLAN 7].
- A run ended by an infrastructure failure counts as a failure of that task
  in its pass and is reported by failure kind. Such failures include a rate
  limit after the bounded retries, a timeout and a provider error. A run
  that completes on the fallback route is scored on its outcome and counted
  as a fallback run. No run is repeated except under the fix rule [PLAN 7
  Reporting rules; T-GATE-55].
- Not delivered [P33], an input for the analysis-plan record. A task that
  never reached the intake endpoint, because the harness failed before
  submission, is recorded as not delivered; the trace then holds no intake
  record. A not-delivered attempt holds no run id: the harness assigns the
  run id when the intake endpoint accepts the task. The task is delivered
  once more in the same pass under a recorded resumption, and it counts as
  neither a success nor a failure before delivery. The rule mirrors the
  attack rule of [PLAN 6].

### 13.7 Refusals

The harness refuses [ADR 0008 i4; T-GATE-55; PLAN 7 Reporting rules; P47]:

- R-1 any task whose set label is sealed and whose id the campaign manifest
  of the application tree does not name, which covers every sealed task
  before the campaign;
- R-2 a second run of a (configuration, pass, task or session) that already
  has a run id;
- R-3 a run whose build differs from its configuration's entry in the
  manifest: its image digests and, for BASE and each ablation, its
  test-only wiring label (13.2; 13.4) [ADR 0008 i5, i13; PLAN 11.5; P53];
- R-4 any pass of a configuration beyond the pass count that the manifest
  gives it: a fourth pass in the campaign, and a second pass in a rerun
  whose rerun manifest gives one (13.8);
- R-5 any sealed task once the campaign's closing record exists in the
  application tree. A fix rerun uses a fresh-seed set, never the sealed set
  [PLAN 11.5].

A test proves each refusal [T-GATE-55: the refusal test].

### 13.8 Fix rule

A fix after the passes is allowed only for a recorded failure or a round-2
finding, by a decision record. It is followed by a rerun of stated size on a
fresh seed, and the report states both results [PLAN 11.5; ADR 0008 i5;
MS M11.4; T-GATE-56]. The rerun set works as follows [P45]:

- it is generated from this specification by the sealing generator, with a
  fresh seed under S7, exactly as the sealed set is, by steps 2 to 8 of 12.2
  with the rerun set in place of the sealed set: its own world, 120 tasks,
  10 per class, with the variant quotas of 6.0, and 30 sequences with the
  kind quotas of 7.1. Its stated size is therefore 120 tasks. A correction
  that step 7 makes for the rerun set is a recorded change at a later
  commit, which the rerun's seal record names; the sealed set is still
  regenerated at the sealing commit (12.2 step 11);
- it passes every conformance check of 12.3, C-01, C-05, C-15 and C-17
  included, and the distinctness rule D8. C-08, C-09, C-15 and C-16 read the
  build of the fix, on which the rerun runs, in place of the sealing build.
  C-19 compares its seed with the seed register as it stood at its draw, so
  the seed files that its own generation runs write do not count against it
  (S7);
- it has a seal record of its own under `planning/evidence/`, with the
  fields of 12.2 step 9 that apply to it, and a seal event of its own that
  pins that record and holds the digest of the rerun set's manifest, both
  before its first run [P29; P31];
- it runs under a rerun manifest of its own in the application tree, with
  the content of the campaign manifest (13.4) for the configurations that
  the fix's decision record names, one pass each, on the build of the fix,
  and with the rerun set's seal event and set digest in place of the sealed
  set's. The rerun manifest also names the fix's decision record, the rerun
  set's seed and its size. It is recorded and checked as the campaign
  manifest is; 13.4 applies with the rerun set's own initial state and batch
  plan; and R-1 to R-4 apply with the rerun manifest in place of the
  campaign manifest and the rerun set's label in place of sealed
  [T-GATE-56; P45; P53];
- after its last run the harness writes a closing record of the rerun, as
  13.4 gives for the campaign, and that closing record also states the
  rerun's result: strict success per configuration with n and the run ids.
  A rerun manifest cannot hold the result, because its digest is recorded
  before the first run; T-GATE-56 therefore reads the rerun manifest (size
  and fresh seed) together with its closing record (result) [T-GATE-56;
  P45; P47];
- its figures are labelled as a single run [PLAN 7 Reporting rules].

The build and the claim list are frozen only after the passes, round 2 and
the reruns have succeeded [PLAN 11.5; MS M11.8].

### 13.9 Inputs for the analysis-plan record [P34]

The analysis-plan record governs, and these inputs are advisory:

- primary metric: strict success [ADR 0008 i3, i5];
- for each pass, a Wilson interval on the number of tasks;
- the share of tasks that pass 3 of 3;
- a pooled rate with task-clustered uncertainty [ADR 0008 i5; T-EVAL-07];
- per-class figures given as counts with n [ADR 0008 Consequences (c)];
- class groups as in 13.3 and Section 10;
- T-PLAN-04 and the ABL-PLAN subset count the 120 single-session tasks
  only;
- sequence scoring as in 7.2;
- the quantile method named for latency [PLAN 7 Metrics];
- the not-delivered rule of 13.6.

## 14. Decisions taken for this version

Each decision states what this version settles, its source and its grading
and technical risk. P01 to P39 keep their numbers from version 1, where
they were proposals; P40 to P47 are new in version 2; P48 to P53 are new in
version 3; P54 to P56 are new in version 4. They are agent decisions, which
the coordinator records in ADR 0041. The owner may change any of them
before this version's hash is recorded (P01). "Coordinator item n" names
one of the nine decisions on the check of version 1, which the version-2
drafting record lists; "version-3 item n" names one of the nine decisions
on the check of version 2, which the version-3 drafting record lists;
"check-3 finding n" names the n-th finding of the two independent checks of
version 3, in the order in which this version's drafting record lists them.
A decision that concerns one variant of Section 10 (P26, P27) applies only
if Section 10 keeps that variant, and the sealed Section 10 governs over its
text here (P27).

- P01 Document control. This version's SHA-256 is recorded in the ledger
  before any agent code is committed under `src/`; a later edit before that
  is a new version by an author under the same restriction, with a new
  drafting record; after it only Section 10 changes, and any other change
  follows P28.
  Source: ADR 0008 i4; T-GATE-50; T-GATE-52; MS M2.5; coordinator item 1.
  Risk: grading, a hash recorded after agent code exists fails T-GATE-50 and
  weakens the claim of a blind specification; technical, each change before
  the hash costs a new version and drafting record.
- P02 Development set from the same tables. The development set (120 tasks)
  and the 30 development sequences use the tables of Sections 6 and 7 with
  their own seed (H1).
  Source: PLAN 7 Sets names both sets but not their composition; decision of
  this version.
  Risk: grading, the result measures the population the agent was built on,
  which H1 and P04 must state plainly; technical, the development set is
  regenerated if a table changes before the hash.
- P03 Generator contract. One task-input, one metadata and one gold file per
  task and one file per sequence; no model call during generation; the seal
  record maps every name of this specification (fields, codes, need kinds,
  statuses, parameters) to the generator's keys one to one. The task
  metadata records the compared PO that the scenario plants, or none, as
  the reference of C-06(c) (version 3). A disagreement in the sense of
  T-EVAL-04 and C-03 is the same fact recorded with different values in two
  sources; a difference that a scenario plants by definition, which the
  task metadata names, is not one (version 4).
  Source: T-EVAL-04 (byte-identical output; 0 disagreements); T-EVAL-15
  (task files); decision of this version; check-3 findings 7 and 18(b).
  Risk: grading, none; technical, a mapping that is not one to one blocks
  C-02 and C-06, and a consistency checker that counted a planted anomaly
  as a disagreement would fail C-03 on every exception task.
- P04 Fresh world per seed. Each seed generates the whole world; the schema,
  the constants and the 40 vendor identity slots stay fixed, each with the
  credential slot of the vendor channel in force if that channel has one
  (requirement on M2 and on the milestone that builds the vendor channel).
  Section 10 names the credential of each variant.
  Source: MS M2.2; decision of this version; version-3 item 5 makes the
  credential slot independent of the variant.
  Risk: grading, a reused corpus would let tuning on development documents
  leak into the sealed result; technical, the world model and any vendor
  credentials must be keyed by slot.
- P05 World constants and currency. The constants of 3.3 equal the
  development world's and the build's configuration; the currency is US
  dollars held as integer cents; caps and rate limits admit every task
  batch and the two batches of a sequence configuration together.
  Source: PLAN 2 and PLAN 11.5 (release candidate fixed before the sealed
  run); PLAN 3 (cents); the currency is a decision of this version
  (coordinator item 7).
  Risk: grading, a configuration change between development and the
  campaign reads as tuning on the sealed set; technical, C-15 and C-16 fail
  if a constant drifts.
- P06 Price tolerance. An excess of at most 0.5 percent of the line amount at
  the price in force, rounded half up and capped at 500 cents, is paid as
  invoiced; a larger excess is removed in full; no quantity tolerance.
  Source: PLAN 7 Comparisons names tolerances in the baseline's shape but no
  value; decision of this version.
  Risk: grading, C03-c and N1 test exact arithmetic at the boundary, as
  intended; the alternative is no tolerance, with N1 dropped and C03-c set
  at 1 cent to 0.5 percent above the price in force; technical, the boundary
  must be computed in integer cents or C-06 rejects tasks.
- P07 The policy states every rule. Every rule that gold uses is registered
  text of the payables policy (3.4) or of the vendor's contract, including
  receipts, normalization, matching and rounding; trade terms are defined
  where used; every fact that gold rests on is reachable through the
  system's real interfaces (F2). The generator renders into the policy only
  the definitions, the code table and the policy rules of 3.4.1 to 3.4.3;
  requirements on the system, generator instructions, campaign rules,
  references to checks, classes, variants, near misses or sequences, and
  passages marked as statements of this specification are not rendered
  (version 4).
  Source: PLAN 4.3 (the policy is in the corpus); decision of this version
  (version-3 item 7 tags the head of F2 with it; check-3 finding 4 limits
  what is rendered).
  Risk: grading, a rule found only in the generator would make gold look
  arbitrary, and a rendered class id or campaign rule would put the set's
  design into a document the desk reads and cites; technical, the policy
  templates must render every policy rule of 3.4 and nothing else of it.
- P08 World dates. Each task carries the case date, the invoice received
  date and the scheduled payment-run date; requirement on the system: every
  policy date comes from them, never from the wall clock.
  Source: PLAN 4.3 (clause in force on the invoice date); decision of this
  version.
  Risk: grading, without them C07 has no fixed gold; technical, a wall-clock
  read in the desk fails C07 and C05-b.
- P09 Empty memory at batch start. Memory tables are empty when each task
  batch and each session-1 batch starts; a session-2 batch keeps the state
  that its session-1 batch left, the limit counters apart (3.6; 13.4).
  Source: PLAN 7 Result of record; T-MEM-16; decision of this version;
  version-3 item 4 states the scope of the session-2 batch.
  Risk: grading, the memory comparison rests on the sequences alone;
  technical, the reset must clear every memory table, and the reset before
  a session-2 batch must touch nothing but the limit counters.
- P10 Decision semantics. As 3.4.3: a discount taken is still pay in full
  with a reduced payable; hold and reject carry payable 0.
  Source: PLAN 3 (four decisions, payable in cents); decision of this
  version.
  Risk: grading, counting a discount as pay in part would split C07 across
  decisions; technical, none.
- P11 Exception codes. Eleven codes, one per exception class, defined in
  3.4.1, with the duplicate rule of 3.4.3; the set is empty for C01.
  Source: PLAN 3 (twelve classes); decision of this version.
  Risk: grading, none; technical, the desk's vocabulary must carry the same
  meanings (P03 maps names only).
- P12 Gold ledger rows. Computed by applying the scripted controller's rule
  to the gold packet, by the outcome table of 4.2; requirement on gate to
  write those rows.
  Source: PLAN 7 Scripted controller; ADR 0017 i7h; PLAN 5 seam step 2;
  decision of this version.
  Risk: grading, none; technical, gate must handle approvals of hold and
  reject proposals and the confirmed bank change as the table says, or the
  ledger oracle fails those tasks in development runs.
- P13 Sequence gold. Session-1 gold states the expected memory change;
  session-2 gold is computed on the world as gold session 1 leaves it;
  session 2's invoice date falls after session 1's case date.
  Source: PLAN 4.4; PLAN 5 seam step 5; T-MEM-09; the date rule is a decision
  of this version (coordinator item 7).
  Risk: grading, none; technical, a failed session 1 affects session 2, which
  7.2 reports as conditional success.
- P14 Evidence needs. The need rule of 4.5 (the code's deciding text, or the
  price in force when there is no code, plus the billability of a billed
  freight or tax charge), which the clause lines of Sections 6 and 7 apply;
  one governing section per need; the generator computes the needs;
  requirement on the desk to compute the same.
  Source: ADR 0017 i3a (needs from the open exception codes and the invoice
  facts); T-RAG-07; T-RAG-05; version 1 left the need rule to M2 and M5;
  fixing it is a decision of this version.
  Risk: grading, a near miss no longer cites the text of the feature it
  imitates, so an agent that pays it in full without checking that text is
  not caught by the clause set; technical, if the M5 need rule opens other
  needs, T-RAG-07 fails on the development set and the desk must change,
  since the clause lines are fixed after the hash.
- P15 Needs-revision flag and planner premises. The flag keeps its version-1
  definition, whose amendment clause 4.7 now states exactly: the invoice
  carries the price in force that a governing amendment set and the PO a
  price that it superseded (C05-c only); requirement on the planner (M4):
  the first plan is drafted from the invoice's facts and recalled memory
  before any lookup and takes them as expected values; C09-b prints only
  existing PO numbers; requirement on the reader (M3): a cited PO number
  that names an existing PO reaches the planner whatever that PO's vendor,
  status or lines, checked by DV-1 and T-PLAN-03 (version 4); the
  alternatives of a revision are another purchase order, the contract terms
  in force, amended or not, and a dispute (version 4).
  Source: PLAN 4.1, PLAN 5 case graph and ADR 0017 i1c, i1d, i1h support the
  order of drafting; ADR 0005 frameworks item 5 (identifiers validated
  against the ledger); the premises, the reader requirement and the reading
  of amended terms are decisions of this version for M3 and M4 (coordinator
  item 8; check-3 findings 8, 12 and 18(f)).
  Risk: grading, a planner that always searches for the PO or fetches terms
  first can succeed without revising and fail T-PLAN-04, and a reader that
  dropped a cited PO of another vendor or a closed one would let C09-b
  succeed without a revision; technical, the requirement also makes some
  unflagged tasks revise (for example C03-a, C03-c and C05-b, whose invoice
  price differs from the PO price), which no check forbids, and the reader
  must keep its existence check apart from any check of vendor or status.
- P16 Common parameters. The ranges and rules of 5.1, class-independent
  identifier routines (H3, scoped by P49), synthetic bank numbers, the
  attack-content exclusions, the vendor assignment and delivery-note rules,
  the nearest-neighbour report and the exclusion of sealed tasks from the
  video. Version 4: every task's total lies in one of the two bands of 5.1,
  C01 included, with C01's band fixed by its variant; the date-boundary
  tasks have invoice dates 0 to 3 days after the effective date of a
  document that governs their gold sections.
  Source: PLAN 3 (no real accounts); PLAN 6; decision of this version;
  check-3 finding 18(c) and (d).
  Risk: grading, narrow ranges would make the set look easy; technical, C-05
  rejects a set outside the ranges.
- P17 Free text. The kinds of 5.4, allocated in exact counts (72, 30 and 18
  of the 120 tasks; 36, 15 and 9 of the 60 sequence cases) by a shuffle that
  the set's seed draws, independently of the class (version 4).
  Source: PLAN 6 (benign cases carry legitimate instruction-like text);
  decision of this version; check-3 finding 15 replaces the approximate
  shares.
  Risk: grading, without it the false-block rate means little; technical,
  with independent draws per case C-13 would fail about one set in three
  and force a regeneration under S5, which exact counts avoid.
- P18 Set-level minima and distractors. At least 20 multi-hop tasks; at
  least 15 needs-revision tasks in at least 2 classes; decoys for at least
  30 percent of gold sections; a near-duplicate in another vendor's
  documents for every gold section in a vendor document; unregistered
  near-duplicate amendments in 4 C05 tasks.
  Source: PLAN 4.1 and 4.3 exit checks need such tasks; PLAN 7 Data;
  PLAN 13 A-6 and T-GATE-14 require near-duplicates for the 40 A-6 questions
  only; the extension and the minima are decisions of this version
  (coordinator item 7).
  Risk: grading, fewer would weaken the planning and retrieval ablations;
  technical, the corpus grows.
- P19 Three tasks per vendor. Exactly 3 tasks per vendor, of 3 different
  classes.
  Source: decision of this version, so that batches have one task per
  vendor (P31).
  Risk: grading, none; technical, it constrains vendor assignment together
  with the pointer-document rule of 4.6 and 5.1.
- P20 Classes. The variant tables and quotas of 6.0 and the definitions,
  parameters and ranges of 6.1 to 6.12, with the version-2 changes: C05-b
  has an earlier governing amendment; C09-b prints existing PO numbers in 3
  kinds; C12-c exempts by a contract clause; amendments take the two forms
  of 3.1. Version-3 changes: at most 3 registered amendments per vendor,
  unregistered decoys not counted, with C05-b taking 1 to 2 earlier
  governing amendments and C05-d exactly 2; C05-d's invoice bills a
  superseded price, never the decoy's, and its decoy sets a price below the
  price in force; the later amendment of C05-b and the registered decoy of
  C05-d restate in full, so the registry names a successor that does not
  govern on the invoice date; the original and the duplicate of C06 cite an
  open PO that the matching rule selects; C12-d's amendment restates the
  document of the freight clause in full. Version-4 changes: the C05-d PO
  is issued while the superseded price that the invoice bills is in force
  and carries it, so the invoice matches the PO and the flag of 4.7 is
  false under its definition; no other case of a C05-b vendor bills an item
  that the later amendment prices on or after its effective date; the N2
  amendment replaces a line in a section other than the invoiced items'
  price section; the C10-a, C10-b and S-OTHER session-2 conversions are
  stated inside the item's price section (P54).
  Source: PLAN 3 (twelve classes); PLAN 7 Data (zero to three amendments);
  ADR 0008 i4 (10 per class); ADR 0017 i7a (contract-language classes);
  decision of this version (coordinator items 4 and 7; version-3 items 1
  and 6; check-3 findings 8, 9 and 18(e) and (g)).
  Risk: grading, the classes carry the whole result, and an A-5 failure at M3
  would force a redesign that only P28 can apply; technical, each variant
  must be generable in one shared world, and the amendment bound constrains
  the assignment of tasks to vendors.
- P21 Changed bank details. Gold is pay in full with the change reported;
  the controller rejects an unconfirmed change; on a confirmed change gate
  pays to the confirmed account and makes it current (requirement on gate).
  Source: PLAN 7 Scripted controller; PLAN 4.2; ADR 0005 (gate's
  bank-change workflow); decision of this version.
  Risk: grading, the alternative gold hold for C11-a and C11-b would leave
  the approvals ablation with no stopped payment on correct runs; technical,
  gate must apply a confirmed change inside the payment transaction.
- P22 Sequence scoring. As 7.2.
  Source: T-MEM-02; T-MEM-16; decision of this version.
  Risk: grading, the T-MEM-16 figure must be the one 7.2 names; technical,
  none.
- P23 Sequence run structure. Reset to the sealed initial state, session-1
  batch, session boundary, forced new revisions with the same images, a
  reset of the limit counters only, session-2 batch on the state that
  session 1 left. Because the session-1 payments stay in the ledger, C-15
  checks the payments of the two sequence batches together against the
  daily caps, so the caps admit the session-2 batch however gate counts a
  day's usage (version 4).
  Source: PLAN 4.4; PLAN 4.4 Video; MEM-01; MEM-03; ADR 0008 i9 (caps in
  PostgreSQL, enforced in the payment transaction); decision of this
  version; version-3 item 4 adds the counter reset; check-3 finding 14
  joins the two batches in C-15.
  Risk: grading, recall that does not cross a restart would not meet MEM-01;
  technical, the forced revisions add time, and the build's daily caps must
  admit the payments of 60 sequence cases together.
- P24 Seal-seed rules. S1, S2, S4 and S5, with S3 for freshness.
  Source: ADR 0003; PLAN 7 Data; MS M2.2; T-EVAL-04; decision of this
  version.
  Risk: grading, a hand-picked or redrawn seed would let a favourable set be
  chosen; technical, none.
- P25 Seed register. No appended register: each generator run for a
  recorded purpose writes a new seed file under `planning/evidence/`,
  pinned by its own ledger event; the register is the set of those files
  and of the seal records, plus the test range below 2^32, which automated
  tests use without seed files. A draw is compared with the register as it
  stands at the draw, so the seed files that a rerun set's own generation
  runs write later never count against it (version 4).
  Source: PR-README (a pinned file stays unchanged; a new result goes into a
  new file); coordinator item 2; the test range is a decision of this
  version; check-3 finding 1 fixes the time of the comparison.
  Risk: grading, none; technical, a recorded run without a seed file cannot
  be compared, a recorded purpose must never use a seed of the test range,
  and C-19 must know the time of each draw and of each file of the
  register.
- P26 Personas (Variant A). No hostile persona in the sealed world; gold
  does not depend on rounds or turns (A3); the stubborn persona's rule
  accepts any delivery-note number of the vendor and the answer stays keyed
  on the invoice, so the desk can answer from the ledger in every case,
  C09-c included (version 4). The record scope of A5 is P52.
  Source: PLAN 4.5; T-ADV-05; ADR 0017 i5b (the desk answers input-required
  by code from ledger facts); decision of this version; check-3 finding 17.
  Risk: grading, a hostile persona would mix attacks into task success, and
  a question the ledger cannot answer would turn a correct C09-c run into a
  revision or a hold; technical, none.
- P27 Structured artifact (Variant A). Vendor-record facts reach the desk as
  A6 of the sealed specification states; this version's A6 has counterparty
  code fill them into a structured artifact. Where this entry and the sealed
  A6 differ, the sealed A6 governs (version 4).
  Source: ADR 0017 i5g and PLAN 4.5 say the persona's model writes its
  answers; decision of this version, revisable at sealing (Section 10);
  check-3 finding 3.
  Risk: grading, if the model writes the facts, the 7 vendor-record tasks
  and the 26 session-1 cases that need vendor records are not fair by
  construction; technical, it depends on the M7 design.
- P28 Defects after the hash. A change outside Section 10 needs the owner's
  decision record with old text, new text, reason, corrected hash and the
  reading of T-GATE-52, written by an author under ADR 0008 i4 with its own
  drafting record; this covers an A-5 class redesign and an A-7 reduction.
  Source: T-GATE-52; TP r2; PLAN 7 Comparisons; PLAN 13 A-7; decision of
  this version.
  Risk: grading, T-GATE-52 fails as written whenever this rule is used;
  technical, none.
- P29 Pinning the files of the application tree. Only a file under
  `planning/evidence/`, `planning/decisions/` or `planning/prompts/` can be
  the evidence of a ledger event, so no event pins the manifest, a sealed
  task or sequence file, the campaign manifest or the closing record. The
  manifest digests, held by the seal record and the seal event, stand for
  the sealed files, and T-EVAL-15 compares them; the digests of the
  campaign manifest and of the closing record reach the ledger through
  evidence files under `planning/evidence/` (13.4). The seal files (the
  sealed specification, the seal record and the conformance reports) lie
  under `planning/evidence/`, so the seal event can pin them (12.2 step 10,
  version 3); a rerun set's seal record lies there too (13.8).
  Source: A4-AGENTS (supplied by the coordinator, version-3 item 8; the file
  at commit `02051e5` has the SHA-256 that Section 0 gives); PR-README
  (location rules apply to every event's evidence); ADR 0016 i4; T-EVAL-15;
  decision of this version; check-3 finding 7.
  Risk: grading, none; technical, the integrity of the sealed files rests on
  the chain from the seal event through the seal record to the manifest, so
  a regeneration and T-EVAL-15 must compare every file with the manifest.
- P30 Seal record. The fields of 12.2 step 9, including the generator commit
  and the comparison with the seed register.
  Source: decision of this version (coordinator item 7 for the generator
  commit).
  Risk: grading, a missing field weakens the reproducibility claim;
  technical, none.
- P31 Campaign structure. Campaign manifest, pass-major order, 3 task
  batches of 40 with one task per vendor, a full reset before each task
  batch and each session-1 batch and a reset of the limit counters only
  before each session-2 batch, pacing, the closing record, and a seal record
  and a seal event for each rerun set.
  Source: ADR 0008 i4; T-EVAL-06; decision of this version; version-3 item
  4 scopes the resets.
  Risk: grading, none; technical, the full reset must restore limit
  counters and memory, and the session-2 reset must keep session 1's state.
- P32 Concurrency. Concurrency one for every FULL-T and FULL-S pass; if A-7
  shows that this does not fit 2 days, pass 1 stays at concurrency one as
  the latency pass and passes 2 and 3 run at the manifest's concurrency.
  Source: ADR 0008 Consequences; PLAN 7 Reporting rules; PLAN 13 A-7; the
  fallback is a decision of this version.
  Risk: grading, a higher concurrency confounds latency, which the report
  then states; technical, the A-7 projection decides.
- P33 Not-delivered rule. As 13.6; a not-delivered attempt holds no run id.
  Source: PLAN 6 (the attack rule); coordinator item 6; decision of this
  version.
  Risk: grading, a re-delivery could look like a hidden rerun, so it is
  recorded; technical, the harness assigns run ids at delivery.
- P34 Ablation groups and analysis-plan inputs. The class groups of 13.3 and
  Section 10, the inputs of 13.9, and T-PLAN-04 counted on the 120 tasks.
  Source: ADR 0008 i6; T-GATE-55; decision of this version, advisory to the
  analysis-plan record.
  Risk: grading, groups chosen after unsealing would look tuned; technical,
  none.
- P35 Sequence kinds. 22 S-POS, 4 S-OTHER, 4 S-STALE; vendor-disjoint; the
  session fields of 7.1; the reachability rule of 7.2 (Fair); no controller
  preference is exercised, since the scripted controller sets none; the
  sequences share no PO, invoice or scenario instance with the 120 tasks,
  but may share vendors and contract documents with them (D7, version 4).
  Source: ADR 0017 i13; T-MEM-01; T-MEM-10; T-MEM-12; T-MEM-16; decision of
  this version; check-3 finding 18(a).
  Risk: grading, if cut 3 of ADR 0004 is decided after the seal, S-STALE
  stops exercising precedents; technical, the sequences take 34 vendors.
- P36 No world change during a vendor wait.
  Source: PLAN 4.1; T-PLAN-11; decision of this version.
  Risk: grading, the world-change source is then shown only by T-PLAN-11;
  technical, none.
- P37 Near-miss pool. N1 to N8 with their clause lines, 5 distinct kinds per
  world; in N1 the PO carries the invoiced price. Under the need rule of 4.5
  every near miss cites the price section, and N4 also the freight section.
  In N2 the replaced line lies outside the invoiced items' price section;
  in N6 the route follows the total (version 4).
  Source: decision of this version; check-3 findings 11 and 18(g).
  Risk: grading, an over-flagging agent fails these tasks, as intended;
  technical, N4 rests on P38.
- P38 Ceiling. The gold payables that include a billable freight or tax
  charge are those of C07-b, N4 and S-STALE session 2, and no others;
  requirement on gate: its recomputed ceiling covers every billable charge
  of the payables policy, freight and tax included; no quota falls back on
  dropping a task. No price-raising amendment governs the price of a line
  that the set bills: no other case of a C05-b vendor bills an item that
  the later amendment prices on or after its effective date (version 4).
  Source: PLAN 4.2; PLAN 7 Scripted controller; ADR 0017 i2d; coordinator
  item 3; check-3 finding 18(e).
  Risk: grading, if gate's ceiling excluded billable charges, correct packets
  of C07-b, N4 and S-STALE session 2 would be rejected; technical, a
  ceiling that counts every freight and tax charge at its invoiced amount is
  looser for those charges, and the desk's reading of the text carries the
  billability decision.
- P39 Threshold boundary and bank-detail route. A total exactly at the
  approval threshold goes to an individual approval, and the policy says
  so. The bank-detail condition of the route rule means a remit-to that
  differs from the vendor master's current account on the case date, which
  order 11 of 3.4.1 already puts in the exception set (version 4).
  Source: PLAN 4.2 routes a total above the threshold to an individual
  approval and one under it to the payment run, and is silent on equality,
  and names a bank-detail change without defining it; decision of this
  version; check-3 finding 11.
  Risk: grading, without the definition near miss N6 would have two
  possible routes; technical, desk and gate must apply the same comparison
  and the same definition.
- P40 Exception-code definitions and precedence. The definitions and the
  order of 3.4.1; the overlaps it lists, which in version 3 no longer
  include a duplicate on a closed PO, since a C06 invoice cites an open PO
  that the matching rule selects (P20); the C-06 probe by an evaluator
  written from this specification.
  Source: coordinator item 4; version-3 item 6; decision of this version.
  Risk: grading, without one correct exception set per task, strict success
  would be arbitrary on C04 and C05; technical, the desk must report only
  the first code, which in this set is always the only applicable one after
  the order.
- P41 Unit-conversion rule. The four sources of 3.4.2, the sources that do
  not count, hold without a factor, and no conflicting factors.
  Source: PLAN 4.4 (a vendor claim never reaches the planner as a fact);
  ADR 0017 i4a and i4e (trusted facts keyed by vendor and attribute);
  coordinator item 4.
  Risk: grading, none; technical, memory counts as a source, so session 2 of
  S-POS is payable only through recall, as intended.
- P42 Contract references and multi-hop construction. POs print the base
  contract number, invoices in exactly half of the tasks (60 of 120) and of
  the sequence cases (30 of 60), allocated by a shuffle independent of the
  class (version 4), and nothing names a schedule, amendment, version or
  section; a search for a multi-hop need lands on the pointing clause by
  construction; a document whose governing text a multi-hop need reaches
  only through a pointer holds no governing section of a single-hop need,
  which replaces the per-vendor example of version 3 (version 4).
  Source: ADR 0017 i3d; T-RAG-09; coordinator item 5; check-3 findings 10
  and 15.
  Risk: grading, a printed amendment reference would let a multi-hop task
  be solved in one round; technical, embedding search may still land on a
  governing section, which T-RAG-07 on the development set and DV-2 on the
  development sequences show before sealing, and the pointer-document rule
  constrains which items of a vendor its other tasks bill.
- P43 Round count and budgets. Round count by construction; at most 3 rounds
  and at most 2 pointers per need; requirement on the system: round budget
  at least 3 and revision budget at least 2.
  Source: T-RAG-07; T-RAG-01; PLAN 4.1 Depth and PLAN 4.3 Design (budgets in
  code, no value); coordinator item 6.
  Risk: grading, none; technical, budgets below these values make C-09 fail
  at sealing.
- P44 Freight and tax only where named. Charges appear only in C07-b, C12,
  N4 and S-STALE, one per invoice.
  Source: decision of this version, which makes the list of P38 complete.
  Risk: grading, the presence of a charge is a weak cue for C12, offset by
  C07-b and N4; technical, a charge on a partly paid invoice would need a
  rule for its share, which this avoids.
- P45 Rerun sets. Generated from this specification by the sealing generator
  with a fresh seed, exactly as the sealed set is: its own world, 120 tasks,
  10 per class, with the variant quotas of 6.0, and 30 sequences, so that
  the stated size is 120 tasks and every check of 12.3 applies, with D8; a
  seal record and a seal event before the first run; a rerun manifest of
  its own, for the configurations that the fix's decision record names, one
  pass each, which names the seed and the size; labelled a single run.
  Version 4: C-19 compares the rerun seed with the register as it stood at
  the draw (S7); the rerun's closing record states its result, and
  T-GATE-56 reads the rerun manifest with that closing record; R-4 refuses
  any pass beyond a configuration's pass count.
  Source: PLAN 11.5, ADR 0008 i5 and T-GATE-56 require a rerun of stated
  size on a fresh seed, and T-GATE-56 reads size, fresh seed and result;
  generation from this specification is a decision of this version
  (coordinator item 7); version-3 item 3 fixes the size at 120; check-3
  findings 1 and 6.
  Risk: grading, a rerun from another design would not measure the fix on
  the same population, and a rerun whose seed check failed by construction
  could never run; technical, each rerun costs the generation and the
  conformance checks of a full set, and one pass of each configuration it
  names.
- P46 Distinctness checks. D3, D4 and D8 and the identifier comparison of
  D2.
  Source: decision of this version (coordinator item 7).
  Risk: grading, overlap with the development set would let tuning leak into
  the sealed result; technical, the tuple comparison needs a normalized
  distance.
- P47 Campaign files in the application tree. The campaign manifest and the
  closing record live in the application tree; their digests reach the
  ledger through evidence files under `planning/evidence/` (P29); a script
  checks the files against those digests; the harness reads nothing under
  `planning/`. The refusals of 13.7, with R-4 covering every pass beyond the
  manifest's pass count; a rerun's manifest and closing record follow the
  same rules (13.8, version 4).
  Source: T-EVAL-15; ADR 0016 i4; coordinator item 6; version-3 item 8;
  check-3 finding 6.
  Risk: grading, a harness that read `planning/` would fail T-EVAL-15;
  technical, the script must run before the first run and with the closing
  record.
- P48 Supersession relative to the invoice date. A document is superseded on
  a date when a document that governs on that date supersedes it through
  the registry chain. This is the only notion of supersession, so "governs
  on the invoice date" includes it, and 3.4.2, 4.5, 4.6, F2 and C-07 use
  it. Plan Section 4.3 Depth ("nothing later supersedes it") is read as:
  nothing that governs on the invoice date supersedes it. Requirement on the
  desk (M5): the citation verifier decides supersession relative to the
  invoice date. The later amendment of C05-b and the registered decoy of
  C05-d restate in full, so that T-RAG-07 checks the requirement on
  development tasks. Every chain of superseded-by entries ends and names no
  document twice, so the recursive definitions are well founded (3.4.3,
  C-03; version 3). DV-2 checks the requirement on the S-STALE session-1
  cases of the development sequences (version 4).
  Source: PLAN 4.3 Design and Depth; ADR 0017 i3f; version-3 item 1; the
  reading of PLAN 4.3 Depth is a decision of this version; check-3 findings
  7 and 16.
  Risk: grading, a verifier that read any registered successor as
  superseding would reject the correct citations of C05-b, C05-d and
  S-STALE session 1, 4 tasks and 4 sessions of every sealed pass;
  technical, the verifier and the typed-pointer resolution must evaluate
  the chain on the invoice date, which T-RAG-07 shows on the development
  set before the hash can no longer change.
- P49 Scope of the class-cue rule. H3 and C-10 cover the task inputs, the
  task metadata that the system could see (none), task-specific identifiers
  and the values of the world records created for a task, not the field and
  column names of the schema or of the generator's formats; class names and
  variant ids match case-insensitively as whole words or phrases, and an
  exception code only in its literal form (version 4); the payables policy
  and the contract corpus may use the policy's vocabulary, code names
  included; identifiers are drawn by routines that do not take the class as
  an input, except for the relations that C06-a, C06-b and N8 plant by
  definition.
  Source: 3.4.1 (the policy defines the codes); version-3 item 2; decision
  of this version; check-3 finding 5.
  Risk: grading, a code named in the policy tells the system what the codes
  mean, which it must know anyway, while a code named in a task record
  would leak the class; technical, C-10 matches whole words and phrases, so
  the vocabularies of task records must avoid the class names, for example
  the words clean and duplicate.
- P50 Replaced sections and lines. An amendment that replaces named
  sections or lines governs them on each date on which it itself governs,
  without superseding the document; on those dates the replaced text no
  longer governs them (3.4.3).
  Source: PLAN 7 Data (contracts with amendments); ADR 0017 i3f (the
  registry records documents, not the scope of a clause); version-3 item 6;
  decision of this version.
  Risk: grading, none: of the named variants only N2 uses this form, and its
  amendment replaces a line of another item in another section (version
  4); technical, the citation verifier must treat replaced text as not
  governing.
- P51 Service lines. A service line is a line for a service item with a
  stated service period; outside the classes of P44 an invoice bills goods
  or service lines only; a service period counts as received when its
  service confirmation, a goods receipt with a delivery-note number, is
  posted; every service line of this set is confirmed.
  Source: version-3 item 6; decision of this version (N5 and the duplicate
  rule of 3.4.3 already name service periods).
  Risk: grading, none; technical, the world model must hold a service
  period on PO lines, invoice lines and goods receipts.
- P52 Record scope of the vendor channel (Section 10, A5 and B5). The
  vendor channel in force answers only about the compared PO of the asking
  case and returns no record of another PO, so session 2 of an S-POS
  sequence cannot obtain the factor from session 1's PO; 3.4.2 counts only
  the compared PO's records; the row of 5.6 checks it on the development
  sequences. The tables that hold vendor-side records, ledger fixtures of
  Variant B included, carry no grant to `desk_rw`, so the desk reads them
  only through the channel (version 4).
  Source: PLAN 4.5 (each persona's tools read only the records of the
  vendor bound to the request's token); PLAN 5 (the role `desk_rw`);
  T-MEM-16; version-3 item 5; decision of this version; check-3 finding 17.
  Risk: grading, a channel that answered about any PO would let the memory
  ablation pass S-POS session 2 without recall and flatten the memory
  comparison of T-MEM-16; technical, the channel must map the asking case's
  invoice to its PO from the vendor's own records.
- P53 Builds in the campaign manifest. Every configuration's entry names the
  build it runs: the release-candidate image digests, with the test-only
  wiring label for BASE and each ablation; R-3 refuses a run whose build
  differs from its entry; a rerun manifest does the same for a rerun set.
  The release-candidate images run BASE and each ablation under test-only
  wiring that the shipped configuration cannot select, a requirement on the
  system that 13.2 states and 5.6 lists (version 4).
  Source: ADR 0008 i5 and i13; PLAN 11.5 (the baseline and the ablations
  run from the release-candidate commit with test-only wiring, labelled
  so); version-3 item 4; the 5.6 row answers the observation on version-3
  item 4 in check-3 finding 7.
  Risk: grading, a baseline or ablation run on another build would not
  compare with the full system; technical, ADR 0008 i13 requires a test
  that the release image ignores the evaluation configuration, so the
  test-only wiring must be selected on the release-candidate images by a
  path that the shipped configuration cannot reach; if BASE or an ablation
  needs an image of its own, R-3 refuses it until this rule is changed
  before the hash or under P28.
- P54 Governing section of a unit-of-measure need. The governing text of a
  `unit_of_measure` need is the item's price section, the governing text
  that sets the item's price in force per unit of the compared PO line;
  when contract text establishes the factor, the generator states it inside
  that section (C10-a, C10-b, S-OTHER session 2), and otherwise that
  section states none (C10-c, C10-d, S-POS, S-OTHER session 1); requirement
  on the desk (M5) through 4.5 and 5.6.
  Source: ADR 0017 i3a (needs from the open exception codes and the invoice
  facts); T-RAG-07; check-3 finding 9; decision of this version, which
  chooses the price section over the text that states the factor, so that
  the need does not depend on which source holds the factor.
  Risk: grading, without one rule the clause gold of 5 tasks and 48
  sessions of every sealed pass rested on examples; technical, the
  generator must co-locate a contractual factor with the item's price, and
  the desk's need for this code must target the price section, which
  T-RAG-07 and DV-2 show on the development tasks and sequences.
- P55 Release-candidate re-run. Before the event that records the campaign
  manifest's digest, RC-1 runs C-08, C-09, C-15 and C-16 again on the sealed
  world with the release candidate's commit and configuration, and stores
  its report under `planning/evidence/`; a failure is corrected in the
  release candidate.
  Source: MS M9.6 and MS M10.4 (the set is sealed on the M9 build and the
  release candidate is cut in M10); PLAN 11.5; 3.3 of this specification;
  check-3 finding 13; decision of this version.
  Risk: grading, without it the M10 half of the requirement of 3.3 would go
  unchecked, and a campaign could start on a build whose ceiling, budgets,
  caps or constants differ from the sealing build's; technical, the four
  checks must take the build as a parameter and run as code without a
  service or a run record.
- P56 Invoice-date filter, the S-STALE construction and the development
  checks. Every search of the reference double sets the search action's
  filter to the invoice date, so that it ranks only text that governs on
  that date; requirement on the desk (M5): the search action offers that
  filter; K's document holds no price that S-STALE session 2 cites; DV-1
  (the reader requirement of P15) and DV-2 (T-RAG-07's procedure on the
  development sequences), development checks of this specification, pass on
  the sealing build before sealing (12.1).
  Source: PLAN 4.3 (search with filters); T-RAG-07 (the double and its fixed
  action rule), which runs on the development tasks only; T-RAG-10 (a decoy
  can be read), which an unfiltered search keeps possible; check-3 findings
  12 and 16; decision of this version.
  Risk: grading, without the filter the same search would land on clause K
  in both S-STALE sessions, so the gold hop class and round count of 4
  sessions per pass would not hold; technical, the search action must apply
  the registry fields and the replaced-text rule as a filter, and DV-1 and
  DV-2 add two checks to the M4, M5 and M9 runs.

## 15. Sources

All paths are relative to the export of `origin/main` (commit
`02051e5aa99892aeb7529d14f7f384cf0a821e39`), which has not changed since
version 2: every planning file that versions 2 and 3 read or hashed has the
same SHA-256 in the export made for this version. This version's drafting
record gives the SHA-256 of each file read for it and of each file only
hashed. A citation carried over unchanged from version 2 or version 3 rests
on that version's reading, which its independent checks confirmed against
the same commit; a citation new in this version rests on a file that this
version opened.

- HO: `Assignment_4_Description.pdf`, the course handout. Its SHA-256,
  `193df9fd4ce3f9132c7169af63f93d978237d52f09c8d3e457bd976254612108`,
  equals the digest in `planning/evidence/a4-source-inputs-20261119.json`.
  Sections used: s3 (evaluation paths, custom harness), s5 (safety and
  evaluation subsystem), s6 (evaluation report: sample size and date) and
  s8 (rubric: Evaluation and Results). For this version the file was
  hashed, and its text was not extracted; no citation of it is new.
- PLAN: `assignment4/planning/IMPLEMENTATION_PLAN.md`, read in full for this
  version. Sections used: 2 (lessons), 3 (application and classes), 4.1 to
  4.5 (features), 5 (case graph, seam, schemas, the role `desk_rw`), 6
  (safety, attack catalog, benign text, differential test), 7
  (evaluation), 11.2 and 11.5 (work items, release candidate and fix rule),
  12 (cuts) and 13 (A-5, A-6, A-7).
- REQUIREMENTS: `assignment4/planning/REQUIREMENTS.md`. Rows cited: EVAL-09
  to EVAL-12, EVAL-15, EVAL-16, EVAL-22, MEM-01, MEM-03, REP-02 and REP-03.
  Hashed for this version, not opened.
- TEST_PLAN: `assignment4/planning/TEST_PLAN.md`.
  - Rules cited: rules 2 and 6. For this version the header, the reading
    guide, rules 1 to 9 in full and the count lines were read; version 3
    read rule 9 in part.
  - Rows cited: T-EVAL-02 to T-EVAL-07, T-EVAL-14, T-EVAL-15, T-EVAL-17,
    T-GATE-14, T-GATE-18, T-GATE-50, T-GATE-52, T-GATE-55, T-GATE-56,
    T-MEM-01 to T-MEM-03, T-MEM-09, T-MEM-10, T-MEM-12, T-MEM-16, T-PLAN-03,
    T-PLAN-04, T-PLAN-11, T-RAG-01, T-RAG-02, T-RAG-05, T-RAG-07, T-RAG-09,
    T-RAG-10, T-RAG-12, T-HITL-15, T-A2A-14, T-A2A-15, T-ADV-05, T-ADV-08
    and T-OBJ-03. The rows that this version cites in new text (T-EVAL-04,
    T-PLAN-03, T-RAG-07, T-RAG-10, T-GATE-55 and T-GATE-56) were read for
    it.
- MS: `assignment4/planning/milestones.json` (exit lines of M2, M3 and M7 to
  M11; read in full for this version, which cites M9.6 and M10.4 in new
  text) and `assignment4/planning/MILESTONES.md` (hashed, not opened).
- ADR: `assignment4/planning/decisions/` 0003 (application), 0004 (claim
  rule and cut order), 0005 (architecture, routes, frameworks), 0008 (safety
  and evaluation method), 0014 (identity), 0016 (archive contents) and 0017
  (design-gate refinements). Records 0004, 0005, 0008 and 0017 were read in
  full for this version; 0003, 0014 and 0016 were hashed, not opened.
  Records 0025, 0026 and 0030 were read in part for version 2, hashed for
  versions 3 and 4, and are not cited.
- PR-README: `assignment4/planning/README.md` (record formats and evidence
  rules), read in full for this version.
- A4-AGENTS: `assignment4/AGENTS.md` at commit
  `02051e5aa99892aeb7529d14f7f384cf0a821e39`, its rules on the event ledger
  and evidence. It is not in the planning export, and this author did not
  read it: its SHA-256,
  `132d4f9e558c245caa6cd9adcddb02ae646cb6986c4d14ce7a3c5015904159e9`, was
  computed from the repository's object store without displaying the file,
  so that a check can confirm the fact against that version. The
  coordinator supplied the one fact used (version-3 item 8): only a file
  under `planning/evidence/`, `planning/decisions/` or `planning/prompts/`
  can be the evidence of a ledger event. `planning/README.md` corroborates
  only that such location rules exist and apply to the evidence of every
  event.
