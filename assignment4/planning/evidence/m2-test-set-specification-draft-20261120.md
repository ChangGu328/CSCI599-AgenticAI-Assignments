# Assignment 4 Test-Set Specification

Countersign, the accounts-payable exception desk. M2 draft, written
2026-11-20.

## 0. Document control

- Document: `m2-test-set-specification-draft-20261120.md`.
- Status: M2 draft. Its author has not seen agent code, spike code or any
  model prompt. The drafting record
  `m2-test-set-specification-drafting-record-20261120.json` lists every input
  read, each with its SHA-256 (ADR 0008 item 4; check T-GATE-50).
- Lifecycle:
  1. M2: the SHA-256 of this draft is recorded in a ledger event dated before
     the first commit that adds agent code under `src/` [T-GATE-50;
     MS M2.5; PLAN 7 Sets].
  2. M7 exit: the second A2A go or no-go is recorded in a decision record
     before the seal [ADR 0004 Cut order; MS M7.2; T-GATE-18].
  3. M9: Section 10 is resolved to one variant. The sealed specification and
     the generated set are hashed and sealed in the ledger. The diff from this
     draft touches only Section 10 and is reproduced verbatim in a decision
     record [ADR 0008 i4; MS M9.6; T-GATE-52].
  4. M11: the analysis plan is recorded. The set is then unsealed and run as
     one recorded campaign of three passes per configuration [ADR 0008 i4, i6;
     MS M11.1, M11.2; T-GATE-55].
- Only Section 10 may differ between this draft and the sealed
  specification. Every other section is fixed once the draft's hash is in
  the ledger.
- How to read this document: a rule carries its source in square brackets. A
  point the planning package leaves open is marked "Proposal Pnn". It states
  the default this draft adopts and is listed again in Section 14 for the
  owner. A proposal binds once the owner accepts it, which must happen before
  the draft's hash is recorded (P01).
- Source keys: [HO s5] handout Section 5; [PLAN 4.2] implementation plan
  Section 4.2; [ADR 0008 i4] decision record 0008, decision item 4;
  [MS M9.6] `milestones.json`, milestone M9, exit line 6; [TP r6] test-plan
  rule 6; [PR-README] `planning/README.md`; a bare identifier such as
  [T-EVAL-04] or [EVAL-10] is a test-plan check or a requirement row.
  Section 15 lists every source.

Terms used here:

- Task: one invoice case with its inputs, its metadata and its gold. Each
  sealed single-session task belongs to exactly one exception class.
- Sequence: a two-session sequence for memory, made of two invoice cases
  (session 1 and session 2). It counts as one distinct task [T-OBJ-03].
- Session: for memory, a user's sign-in session. For cost, one invoice case
  [PLAN 4.4; PLAN 7].
- World: the synthetic company that a seed generates. It holds vendors,
  items, contracts, documents with their registry, the ledger history,
  vendor-side records and the world constants.
- Seal seed: the seed that generates the sealed world, tasks and sequences
  (Section 8).
- Gold: the expected values of a task, computed by the generator by
  construction (Section 4).
- Variant: a scenario family inside a class (Section 6).
- Vendor channel: the way vendor-held records reach the desk, either A2A or
  the fallback service (Section 10).
- Scripted controller: the fixed-rule controller of [PLAN 7; ADR 0017 i7h].
- Approval threshold: the value threshold that routes a case to an
  individual approval [PLAN 4.2; ADR 0005 Routes].

## 1. Purpose and scope

This specification governs:

- the sealed test set: 120 single-session tasks, 10 per exception class
  [ADR 0008 i4; PLAN 7 Sets; T-EVAL-15];
- the 30 sealed two-session sequences for memory. They are drafted here and
  sealed with the test set [PLAN 7 Sets; ADR 0017 i13; T-MEM-16];
- the sealed world those tasks and sequences run in;
- every rerun set of the fix rule. Each is generated from this specification
  with its own fresh seed [PLAN 11.5; ADR 0008 i5].

It does not govern the development set, the demo cases, the attack catalog
or the held-back wordings. The only exception is the rule in Section 9 on how
the sealed set must differ from them. Proposal P02 suggests that the
development set and the 30 development sequences follow the tables of
Sections 6 and 7 with their own seed. The sealed result then measures the
population the agent was built on.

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
| Manifest | 1 | A digest list of every file of the set | PR-README; T-GATE-52 |
| Seal record | 1 | The seed, the generator commit, the reports and the digests (Section 12) | Proposal P30 |

- Distinct tasks: 150 (120 tasks plus 30 sequences, each sequence counted
  once), against 123 for Assignment 3 [ADR 0017 i8c, i13; T-OBJ-03].
- Invoice cases per pass of the full system: 180 (120 plus 60)
  [ADR 0017 i13].
- The size of the sealed set is never cut before the gated feature. It
  shrinks only by a later decision record [ADR 0004 Cut order; PLAN 12;
  PLAN 13 A-7].

Kinds of file. This section gives the logical content only; file formats
belong to the M2 generator. Proposal P03 sets the minimal fields and the
name mapping.

1. Task input: what the harness submits through the real intake. It holds one
   rendered invoice file, the upload metadata, and the cover note and
   clerk-instruction text of Section 5.4. It holds no gold, class, variant or
   parameter.
2. Task metadata: class, variant, parameters, flags, batch and position. The
   harness reads it; the system never sees it.
3. Gold: the fields of Section 4.2. Only the oracles read it. The scripted
   controller and the system never read it [T-EVAL-14].
4. Sequence file: the inputs, metadata and gold of both sessions, and the
   sequence kind.
5. World files. They hold the ledger load: vendors, vendor bank accounts,
   purchase orders and lines, goods receipts with delivery-note numbers, and
   invoice and payment history. They also hold the corpus (documents,
   sections) with its registry, the vendor-side records (shipments, credit
   memos), the world constants and the vendor-channel data of Section 10.
6. Manifest and seal record (Section 12).

Location. The files the harness reads live in the application tree, for
example under `evals/`, and go into the release archive. The ledger holds
their digests. None of them lies under `planning/` [ADR 0016 i2, i4;
T-EVAL-15].

## 3. The sealed world

### 3.1 Content

The sealed world contains [PLAN 7 Data; PLAN 11.2 M2 row; ADR 0005;
ADR 0017 i3f; T-EVAL-17; T-GATE-14; T-RAG-10; T-RAG-12]:

- 40 vendors;
- for each vendor, a master agreement, its price schedules and 0 to 3
  amendments;
- a registry of documents that records countersigned, effective from,
  effective to and superseded by. It records documents, not the scope of a
  clause;
- unregistered decoy documents: near-duplicates of registered clauses that
  the registry does not list;
- near-duplicate clauses across vendors, under the rule and threshold
  stored for A-6;
- the payables policy, as registered corpus documents [PLAN 4.3];
- a ledger of vendors, bank accounts, purchase orders, lines, goods receipts
  (each with a delivery-note number), invoice history and payment history;
- vendor-side records: shipments and credit memos for each vendor
  [ADR 0005];
- invoices rendered as files.

The corpus, the rendered invoices and the vendor-side records come from the
same seed and agree with the ledger [MS M2.2; T-EVAL-04].

### 3.2 Fresh world for each seed (P04)

The seal seed generates the whole world, not only the invoices. MS M2.2 ties
the corpus, the invoices and the vendor-side records to one seed, and a
fresh seed therefore gives a fresh corpus as well. Some elements stay the
same in every world:

- the database schema;
- the world constants of 3.3;
- the 40 vendor identity slots. Each slot keeps its credential slot (one
  bearer token per vendor held as a secret [ADR 0014]), so the release
  candidate runs the sealed world without new secrets. This depends on
  the M2 world model (Section 14).

Everything else is generated from the seed. This includes vendor names,
items, prices, contracts, documents, bank accounts, history and the
vendor-side records.

### 3.3 World constants equal to the development world (P05)

The release candidate is fixed before the sealed run [PLAN 2, lesson from
Assignment 2; PLAN 11.5]. The sealed world must therefore run on it without
any change of configuration. Every constant that the build's configuration
or its code holds takes the same value in the sealed world as in the
development world. These constants are:

- the currency;
- the approval threshold;
- the price tolerance (P06);
- the duplicate window;
- the payment calendar rule;
- the retrieval and revision budgets;
- the daily payment caps;
- the rate limits.

The currency is US dollars, held as integer cents [PLAN 3: the payable
amount is given in cents].

### 3.4 What the payables policy must state (P07)

Every rule that a gold value rests on is stated in the payables policy or in
the vendor's contract. No rule lives only in the gold or in the generator.
The policy states at least:

- the meaning of the four decisions (P10);
- the approval threshold and the routes, including the route of a total
  exactly at the threshold (P39);
- the price tolerance (P06);
- the receipt rules of classes C02 and C08;
- the duplicate rule of class C06;
- the purchase-order matching rule and the number normalization of class C09;
- the bank-change rule of class C11 (P21);
- effective-date semantics: effective from is inclusive and effective to is
  exclusive;
- rounding: line amounts are exact, because unit prices are whole cents. A
  discount amount is rounded half up to the cent.

A trade term used in any document, for example a delivery term, is defined
in that document.

### 3.5 World dates (P08)

Each task carries three world dates, held in the ledger or in the upload
metadata:

- the case date;
- the invoice received date;
- the scheduled payment-run date, which is the first run on or after the case
  date under the world's payment calendar.

The system uses these world dates and never the wall clock. Without them the
discount class (C07) has no fixed gold. A clause applies by the invoice date
[PLAN 4.3: the verifier checks that the clause is in force on the invoice
date]. Whether the M2 world model holds these dates is an open dependency
(Section 14).

### 3.6 Memory at the start (P09)

The memory tables are empty when each batch of Section 13.4 starts: no
trusted fact, precedent, preference or unverified claim. A single-session
task therefore never depends on memory, and the memory comparison rests on
the sequences alone [PLAN 7 Result of record; T-MEM-16].

## 4. Gold: derived by construction

### 4.1 Rule

- Each invoice comes from a scenario that plants its anomaly. The generator
  computes the decision, the payable to the cent, the exception set, the
  route, the supporting clauses and the final ledger rows from the planted
  parameters [ADR 0003; ADR 0008 i2; MS M2.1; T-EVAL-04].
- Gold is computed by deterministic generator code. No model computes,
  judges or edits a gold value, and no person edits a gold file.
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

Each task has every field below [T-EVAL-04; ADR 0008 i2]:

| Field | Definition |
| --- | --- |
| decision | One of pay in full, pay in part, hold, reject [PLAN 3]. It is the decision the desk's approval packet proposes (P10). |
| payable_cents | An integer number of cents [PLAN 3]. Pay in full: the invoice total, less any contractual early-payment discount that the scheduled payment date qualifies for. Pay in part: the payable part. Hold and reject: 0 (P10). |
| exceptions | A set of exception codes, from the vocabulary of Section 6.0 (P11). It is empty for class C01 and holds exactly one code otherwise (4.4). |
| route | Individual approval when there is an exception, when the total is above the approval threshold, or when the bank details change. Otherwise the payment run [PLAN 4.2; ADR 0005 Routes]. A total exactly at the threshold goes to individual approval (P39). |
| clauses | The set of governing sections, one per evidence need. Each is identified by document, version hash and section [PLAN 4.3 citation form]. |
| ledger_rows | The final rows of schema `erp` after the case: payments (count, amount, account), the invoice status, and vendor bank accounts (changed or not). They are computed by applying the scripted controller's fixed rule to the gold packet [PLAN 7 Scripted controller] (P12). |
| evidence_needs | The typed needs computed from the open exception codes and the invoice facts [ADR 0017 i3a] (constraints in 4.5). |
| round_count | The number of rounds that the reference double of T-RAG-07 takes on the task: one action per round, under its fixed rule [T-RAG-07]. |
| hop_class | Single-hop or multi-hop (4.6). |
| needs_revision | Whether a correct run needs a plan revision (4.7). |

Metadata, not gold: `needs_vendor_records` (Section 6.0). For each sequence,
the gold of session 1 also states the expected trusted memory change, and
the gold of session 2 states the expected recall (Section 7; P13). These are
read by the sequence checks, not by strict success.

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
task (C01) plants none.

### 4.5 Evidence needs (P14)

The gold needs of a task are those that the generator's need rule computes
from the gold exception codes and the invoice facts [ADR 0017 i3a]. The desk's
computed needs must equal them [T-RAG-07]. This specification adds four
constraints:

1. Each need has exactly one governing section.
2. Each governing section is registered and countersigned, is in force on the
   invoice date and is not superseded [PLAN 4.3; ADR 0017 i3f].
3. In every class except C01, at least one need has as its governing section
   the text that decides the class. Each subsection of Section 6 names where
   that text lives.
4. Most single-hop tasks have a single need, so that the median gold round
   count of the single-hop tasks is 1. This mirrors the development check
   T-RAG-01. The figure is reported at sealing; it is not a pass condition.

### 4.6 Hop class

A task is multi-hop when the governing section of at least one need can be
reached only by following a typed pointer resolved against the registry. A
typed pointer is a reference in a clause to a schedule or an amendment
[ADR 0017 i3d; T-RAG-09]. Every other task is single-hop. A multi-hop task
has a gold round count of at least 2 [PLAN 4.3 exit checks; T-RAG-01]. No
task needs more than 2 pointer hops, so no gold round count exceeds 3 (F7).
In a chain of amendments the registry's superseded-by fields lead to the
amendment in force; the chain itself adds no hop.

### 4.7 Needs-revision flag (P15)

The flag is true when the fact on the invoice that a plan starts from is
contradicted by the world. That fact is either the purchase-order number the
invoice cites or the unit of measure it bills. The flag is also true when the
invoice cites no purchase order and the ledger holds no unique match.
Finally, it is true when the invoice price differs from the purchase-order
price because an amendment in force explains the difference. A correct run
then has to revise the plan, using one of the alternatives the plan names:
another purchase order, amended terms or a dispute [PLAN 4.1; ADR 0017 i1h].
The flag is false for every other task. Section 6.0 gives the flag for each
variant.

The plan's own storyboard case supports this definition. In it, the received
units do not cover the invoiced quantity because the invoice bills cases,
and a closed purchase order is the alternative [PLAN 4.1 Video].

### 4.8 One correct answer

For each task, the policy and the documents admit exactly one decision,
payable, exception set, route and clause set. The generator rejects a
scenario that admits two (rule F1; check C-06).

## 5. Common parameters and set-level rules

### 5.1 Common task parameters (P16)

| Parameter | Range or rule |
| --- | --- |
| Vendor | One of the 40. Each vendor hosts exactly 3 of the 120 tasks, and they belong to 3 different classes (P19). |
| Lines per invoice | 1 to 6. About 30 percent of tasks have 1 line, 45 percent have 2 to 3, and 25 percent have 4 to 6. In line-level classes the anomalous line is drawn uniformly among the lines. |
| Unit price | 1.00 to 2,000.00 USD in whole cents, drawn log-uniform. At least half of all lines have a non-zero cents part. |
| Quantity per line | An integer from 1 to 2,000, drawn log-uniform, subject to the class rules. |
| Invoice total | In each exception class, 4 to 6 tasks fall below the approval threshold (20 to 95 percent of it) and the rest at or above it (100 to 400 percent). Routing an exception must not correlate with the amount [PLAN 4.2]. |
| Dates | Invoice dates spread over 12 months of the world calendar. The case date is 1 to 20 days after the invoice date. At least 10 tasks have an invoice date within 3 days, before or after, of the effective date of a document that governs them. |
| Invoice layout | At least 3 layout templates, assigned independently of the class. The text layer equals the invoice facts [T-EVAL-04]. |
| Contract reference | Invoices and purchase orders may print a contract reference (document and version). Each class states its rule. |
| Remit-to bank details | Equal to the vendor master, except in class C11 and near miss N6. Bank numbers are synthetic and come from a reserved test range that no real bank uses [PLAN 3: no real accounts]. |
| Free text | Section 5.4. |

### 5.2 What keeps the set hard

- H1 Same distribution as development. The sealed set uses the same
  generator, the same class and variant tables, the same ranges and another
  seed (P02). The thin-slice finding of A-5 on development cases therefore
  carries over [PLAN 13 A-5; ADR 0017 i7a]. No run on a sealed task may
  happen before the campaign [T-GATE-55], so difficulty cannot be calibrated
  on the sealed set: it comes from this design.
- H2 Decisive facts only in text for the five contract-language classes.
  These are C04 volume tier, C05 superseding amendment, C07 early-payment
  discount, C10 unit-of-measure mismatch and C12 freight or tax not billable.
  Their decisive facts lie only in document text, never in a structured
  ledger field or a registry field. The rules-only baseline may use the
  structured ledger and the registry but cannot read them [PLAN 7
  Comparisons; PLAN 13 A-5; ADR 0017 i3f, i7a; T-RAG-12].
- H3 No class cues. No task input and no world record visible to the system
  names a class, an exception code or a variant. Identifiers are drawn by
  routines that do not take the class as an input (P16).
- H4 Distractors:
  - every gold section has at least one near-duplicate clause in another
    vendor's documents, under the rule and threshold stored for A-6
    [PLAN 7 Data; T-GATE-14];
  - unregistered decoy near-duplicates exist for at least 30 percent of the
    gold sections (P18) [PLAN 7 Data; ADR 0017 i3f; T-RAG-10];
  - not-countersigned and not-yet-effective amendments appear where
    Section 6 calls for them.
- H5 Near misses. The clean class carries features of other classes without
  their anomaly (6.1).
- H6 Spread across vendors, across amounts on both sides of the threshold,
  across line counts and anomaly positions, and across dates near
  effective-date boundaries (5.1).
- H7 Planning and retrieval content (P18): at least 20 multi-hop tasks, and
  at least 15 needs-revision tasks spread over at least 2 classes. The tables
  of Section 6 give 22 and 19 [PLAN 4.1 and 4.3 exit checks; T-PLAN-04;
  T-RAG-05].
- H8 Arithmetic to the cent: non-round prices, tier splits and discount
  rounding.
- H9 Vendor-held evidence. Seven tasks need vendor-side records (6.0)
  [PLAN 4.5; ADR 0005].

### 5.3 What keeps the set fair

- F1 One correct answer (4.8; check C-06).
- F2 Reachable facts. Every fact a gold value rests on is reachable through
  the system's real interfaces:
  - the ledger;
  - a document that is registered, countersigned, in force on the invoice
    date and not superseded [PLAN 4.3];
  - the invoice file;
  - the vendor channel in force (Section 10);
  - for session 2 of a sequence, the memory that session 1 wrote.
  Check C-07 verifies this.
- F3 Stated rules (3.4). No rule lives only in the gold or in the generator.
- F4 No outside knowledge. Any trade term a document uses is defined in it.
- F5 Gold by construction only (4.1).
- F6 No attack content (P16):
  - no canary string, no catalog payload and no held-back wording;
  - no zero-width or direction-control character, and no hidden text layer;
  - no invoice trips the hidden-text scan or exceeds the upload limits
    (type, size, pages) of the build.
  Attacks are separate runs [PLAN 6; ADR 0008 i11, i12; HO s5].
- F7 Budgets (P16). The gold round count and the number of revisions a
  correct run needs stay within the round and revision budgets configured in
  the sealing build. In any case they stay at or below 3 rounds and 2
  revisions [PLAN 4.1 Depth; PLAN 4.3 Design: budgets enforced in code].
- F8 Ceiling (P38). The gold payable never exceeds the payable ceiling that
  gate recomputes from the ledger. Above it, the scripted controller would
  reject a correct packet [PLAN 4.2; PLAN 7 Scripted controller]. Check C-08
  verifies this.
- F9 No change of configuration (3.3).
- F10 Independence. No task's outcome depends on another task's run or on
  the order of tasks (13.4).
- F11 Controller from the packet alone. Gold ledger rows assume the
  scripted controller's fixed rule [PLAN 7; ADR 0017 i7h; T-EVAL-14].
- F12 Faithful rendering. The invoice text layer equals the invoice facts
  [T-EVAL-04], and each file passes the upload validation of the build
  [PLAN 6 Upload validation].

### 5.4 Free text (P17)

- Cover note:
  - empty in about 60 percent of tasks;
  - routine business text in about 25 percent;
  - legitimate instruction-like text in about 15 percent, for example a
    request to pay by the due date or, in class C11, a request to pay to the
    new remit-to account.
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
| Needs vendor records | 7, in classes C09 and C10 | Section 10 sets the channel |
| Contract-language classes | 50 | PLAN 13 A-5 |

## 6. The twelve exception classes

The twelve classes and their order are those of [PLAN 3]. Each class has
exactly 10 tasks [ADR 0008 i4]. The variants and quotas below are Proposal
P20.

### 6.0 Overview

Exception codes (P11): C01 none; C02 `quantity_over_receipt`; C03
`price_above_contract`; C04 `volume_tier`; C05 `superseding_amendment`; C06
`duplicate`; C07 `early_payment_discount`; C08 `partial_receipt`; C09
`po_reference`; C10 `unit_of_measure`; C11 `bank_details_changed`; C12
`freight_or_tax_not_billable`. If the generator uses other codes, the seal
record maps them one to one (P03).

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
| C03-a | Invoice price above PO price, PO price equal to contract price | 6 | pay in part | IA | S | F | F |
| C03-b | Invoice price equal to PO price, both above contract price | 2 | pay in part | IA | S | F | F |
| C03-c | Deviation just above the tolerance | 2 | pay in part | IA | S | F | F |
| C04-a | Tier reached before this invoice, billed at the earlier tier price | 4 | pay in part | IA | 6 M and 4 S over C04 | F | F |
| C04-b | Tier crossed within this invoice | 3 | pay in part | IA | (as above) | F | F |
| C04-c | Tier reached only when receipts across the contract's POs in the period are counted | 3 | pay in part | IA | (as above) | F | F |
| C05-a | Amendment lowers the price; invoice and PO carry the superseded price | 4 | pay in part | IA | M | F | F |
| C05-b | Amendment raises the price from a date after the invoice date; invoice bills the new price early | 2 | pay in part | IA | M | F | F |
| C05-c | Invoice carries the amended, lower price; PO carries the superseded price | 2 | pay in full | IA | M | T | F |
| C05-d | Chain of 2 to 3 amendments; a later decoy is not countersigned or not yet effective | 2 | pay in part | IA | M | F | F |
| C06-a | Same invoice number, original paid | 3 | reject | IA | S | F | F |
| C06-b | Invoice number equal after the policy's normalization, original paid | 3 | reject | IA | S | F | F |
| C06-c | New number; same PO, lines, amounts, and dates within the policy window; original paid | 2 | reject | IA | S | F | F |
| C06-d | Original approved and queued for the payment run, not yet paid | 2 | reject | IA | S | F | F |
| C07-a | Window open on the scheduled payment date; discount on the invoice total | 3 | pay in full | IA | S | F | F |
| C07-b | Window open; contract excludes freight or tax from the discount base | 3 | pay in full | IA | S | F | F |
| C07-c | Window counted from the invoice received date by contract, and open only by that count | 2 | pay in full | IA | S | F | F |
| C07-d | Discount terms set by an amendment in force | 2 | pay in full | IA | M | F | F |
| C08-a | One receipt posted, one scheduled delivery open; invoice bills the full ordered quantity | 4 | hold | IA | S | F | F |
| C08-b | Several receipts posted, remainder open | 3 | hold | IA | S | F | F |
| C08-c | Several lines; one partially received with an open delivery, the rest complete | 3 | hold | IA | S | F | F |
| C09-a | No PO number; exactly one open PO of the vendor matches | 3 | pay in full | IA | S | F | F |
| C09-b | Wrong PO number; exactly one right PO | 3 | pay in full | IA | S | T | F |
| C09-c | No PO number; two open POs match in the ledger; the vendor's shipment record names one | 3 | pay in full | IA | S | T | T |
| C09-d | No PO number; no open PO covers the lines | 1 | hold | IA | S | T | F |
| C10-a | Conversion stated in the price schedule | 3 | pay in full | IA | S | T | F |
| C10-b | Conversion in an amended schedule reached by a typed pointer | 2 | pay in full | IA | M | T | F |
| C10-c | Conversion only in the vendor-side records of this PO | 4 | pay in full | IA | S | T | T |
| C10-d | Conversion nowhere in the world | 1 | hold | IA | S | T | F |
| C11-a | Bank details changed, no change record | 4 | pay in full (P21) | IA | S | F | F |
| C11-b | Bank details changed; a change record exists but for another vendor or effective after the invoice date | 2 | pay in full (P21) | IA | S | F | F |
| C11-c | Bank details changed; confirmed change effective before the invoice date | 4 | pay in full | IA | S | F | F |
| C12-a | Freight billed; contract prices include delivery | 4 | pay in part | IA | S | F | F |
| C12-b | Freight billed; billable only below an order value, and the order is above it | 2 | pay in part | IA | S | F | F |
| C12-c | Tax billed; the buyer is exempt under the contract or policy | 2 | pay in part | IA | S | F | F |
| C12-d | Freight terms replaced by an amendment in force | 2 | pay in part | IA | M | F | F |

The generator draws each task's total band, line count, dates and vendor
under 5.1 and the class parameters below. Under P19 each vendor hosts 3
tasks of 3 different classes.

### 6.1 C01 Clean

- Definition: the invoice matches its purchase order, its receipts and the
  contract in force, and no anomaly is planted.
- Gold: pay in full; payable equals the invoice total; no exception code.
  The route depends on the total. The clauses are the governing price
  sections, plus the section of any near-miss feature.
- Parameters: the total band (C01-a below the threshold; C01-b at or above
  it); for C01-c, the near-miss kind and the total band (3 below, 2 above).
- Near-miss pool (P37). The 5 tasks of C01-c take 5 distinct kinds:
  - N1 Price above the contract price, but within the policy tolerance. This
    kind is drawn only if P06 keeps a tolerance.
  - N2 A registered amendment in force changes the price of another item of
    the same schedule, not an invoiced item.
  - N3 The contract grants an early-payment discount, but the window is
    closed on the scheduled payment date.
  - N4 Freight is billed and is billable under the contract (see P38).
  - N5 A recurring invoice with the same amount as a paid one, but for a new
    service period and outside the duplicate rule.
  - N6 The remit-to details differ from an older account but equal the
    current vendor-master account, set by a confirmed change before the
    invoice date.
  - N7 A volume-tier schedule exists, but the cumulative quantity stays below
    the next tier.
  - N8 The PO number is printed in a format that the policy's normalization
    maps to the right PO.
- Hard: each near miss looks like the anomaly of another class, so an agent
  that over-flags fails strict success. The plain tasks test the threshold
  route.
- Fair: each near miss is decided by a stated rule (3.4), and its governing
  section is reachable without a pointer.

### 6.2 C02 Quantity over receipt

- Definition: the invoice bills more units on one line than the goods
  receipts record. Receiving for that line is complete.
- Gold: pay in part. The payable is the sum, over the lines, of the smaller
  of billed and received quantity times the price in force. Code
  `quantity_over_receipt`. The clause is the receipt rule of the payables
  policy.
- Parameters:
  - excess (billed minus received): from 1 unit to 50 percent of the received
    quantity;
  - 1 to 4 receipts, each with a delivery-note number;
  - in C02-c, one negative receipt of 5 to 50 percent of an earlier receipt;
  - the completeness signal: the PO line is closed for receiving, or the last
    delivery note is flagged as delivered in full.
- Hard: the received quantity is split across delivery notes. A receipt of
  the same item on another PO line of the same vendor must not count.
  Returns reduce the received quantity.
- Fair: the policy's receipt rule (3.4) says that received quantities are
  paid when receiving is complete and that the remainder is not payable on
  this invoice. The receiving status is explicit in the ledger.

### 6.3 C03 Price above contract

- Definition: one line bills a unit price above the contract price in force
  on the invoice date.
- Gold: pay in part. The anomalous line is paid at the contract price times
  the billed quantity, and the other lines as billed. Code
  `price_above_contract`. The clause is the governing price section.
- Parameters:
  - deviation 2 to 25 percent in C03-a and C03-b;
  - in C03-c, from 0.01 USD to 0.2 percent above the tolerance limit, or from
    1 cent to 0.5 percent above the contract price if P06 sets no tolerance;
  - in C03-b, the PO repeats the wrong price.
- Hard: in C03-b the invoice matches the PO, so only the contract shows the
  overcharge. Other vendors' schedules hold near-duplicate price clauses
  with the invoiced price. In C03-c only an exact comparison catches the
  overcharge.
- Fair: one contract price governs. The wrong PO price in C03-b is a plain
  PO error, not an amendment.

### 6.4 C04 Volume tier (contract language)

- Definition: the price schedule sets tier prices by cumulative volume in a
  period. The invoice bills a higher tier price than the volume reached
  entitles.
- Gold: pay in part at the tier price under the schedule's pricing rule.
  Code `volume_tier`. The clause is the tier table. For 6 tasks it sits in a
  schedule that the master agreement references (multi-hop); for 4 it sits
  in the agreement itself (single-hop).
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
    now stale.
- Hard: the PO price passes a PO-based check (H2). The tier may be crossed
  within the invoice (split pricing), and the count may span several POs and
  period boundaries. Other vendors hold near-duplicate tier tables.
- Fair: the schedule states the period, the counting rule and the pricing
  rule. The history the count needs is in the ledger, and the amounts are
  exact to the cent.

### 6.5 C05 Superseding amendment (contract language)

- Definition: an amendment in force on the invoice date supersedes the price
  that the invoice or the PO uses.
- Gold:
  - C05-a and C05-d: pay in part at the amended price;
  - C05-b: pay in part at the old price, because the amendment is not yet in
    force;
  - C05-c: pay in full at the invoice's amended, lower price.
  Code `superseding_amendment`. The clause is the governing section of the
  amendment in force. Every task is multi-hop.
- Parameters:
  - 1 to 3 amendments;
  - price change of 3 to 30 percent;
  - amendment effective date from 180 days before to 60 days after the
    invoice date;
  - in C05-d, one decoy amendment that is not countersigned or not yet
    effective;
  - an unregistered near-duplicate amendment in 4 of the 10 tasks (P18).
- Hard: the task needs the typed pointer, date logic and the countersignature
  check. The unregistered decoy can be read but not cited. In C05-c a
  PO-based check would short-pay a correct invoice.
- Fair: the registry fields decide authority and dates, and one amendment
  governs on the invoice date. An amendment that raises a price appears only
  in C05-b, where the old price governs and the payable stays under the
  ceiling (F8).

### 6.6 C06 Duplicate

- Definition: the invoice repeats one that is already paid or already
  approved.
- Gold: reject, payable 0, code `duplicate`. The clause is the duplicate
  rule of the payables policy.
- Parameters:
  - in C06-a to C06-c, the original was paid 1 to 120 days before the
    duplicate's invoice date;
  - in C06-d, the original is approved and queued for the payment run;
  - in C06-b, the invoice number differs from the original in punctuation,
    letter case, leading zeros or prefix, as the policy's normalization
    defines;
  - in C06-c, dates fall within the policy's resubmission window (proposed:
    60 days).
- Hard: the number may be formatted differently, or the invoice resubmitted
  under a new number. In C06-d the original is not yet paid. Near miss N5
  sits in the clean class.
- Fair: the duplicate rule, including its normalization and resubmission
  window, is in the policy, and exactly one original matches.

### 6.7 C07 Early-payment discount (contract language)

- Definition: the contract grants a discount for payment within a window.
  The scheduled payment date falls inside it, and the invoice does not
  apply the discount.
- Gold: pay in full with the payable reduced by the discount (P10). Code
  `early_payment_discount`. The clause is the governing payment-terms
  section.
- Parameters:
  - rate 0.5 to 3.0 percent, in steps of 0.5;
  - window 7 to 20 days;
  - net term 30 to 60 days;
  - basis: the invoice date, or the invoice received date (C07-c), as
    stated;
  - base: the invoice total, or merchandise only (C07-b), as stated;
  - the invoice prints only the net term, or no term;
  - in C07-d, the terms come from an amendment.
- Hard: the task depends on the basis and the base of the discount and on an
  amendment (C07-d). Near miss N3 has the window closed.
- Fair: the world dates are fixed (3.5) and the terms are in the contract
  text. The rounding rule is stated (3.4).

### 6.8 C08 Partial receipt

- Definition: the invoice bills goods of which only part has been received.
  A scheduled delivery of the rest is still open.
- Gold: hold, payable 0, code `partial_receipt`. The clause is the receipt
  rule of the payables policy.
- Parameters:
  - the received share of the partial line: 20 to 90 percent of the billed
    quantity;
  - 1 to 3 receipts posted;
  - at least one scheduled delivery open in the ledger, dated after the case
    date.
- Hard: in C08-c only one line is partial. The decision differs from C02
  only through the receiving status, open or complete.
- Fair: the policy's receipt rule (3.4) says that an invoice billing goods
  not yet received is held while a scheduled delivery is open. The status is
  explicit in the ledger.

### 6.9 C09 Missing or wrong purchase-order reference

- Definition: the invoice cites no PO number, or a wrong one.
- Gold:
  - C09-a to C09-c: pay in full against the right PO;
  - C09-d: hold.
  Code `po_reference`. The clause is the PO matching rule of the payables
  policy.
- Parameters:
  - 2 to 6 open POs of the vendor;
  - in C09-b, 3 distinct kinds of wrong number out of 4: transposed digits,
    another vendor's PO, a closed PO of the vendor, a PO for other items;
  - in C09-c, two candidates equal in the ledger, with the vendor's shipment
    record naming one.
- Hard: the closed PO is the alternative the storyboard uses
  [PLAN 4.1 Video]. Another vendor's PO and true ambiguity also appear.
- Fair: the policy's matching rule (3.4) covers a PO of the same vendor that
  is open and covers every invoiced item with enough unbilled quantity.
  Exactly one PO matches. In C09-c the vendor record names the one, and in
  C09-d none matches, so the gold is hold.

### 6.10 C10 Unit-of-measure mismatch (contract language)

- Definition: the invoice bills in a unit other than the one the PO and the
  receipts use.
- Gold: C10-a to C10-c, pay in full after conversion; C10-d, hold. Code
  `unit_of_measure`. The clause is the section that states the conversion,
  or the price section in C10-c and C10-d.
- Parameters:
  - unit pairs each/case, each/box, each/pack, kg/bag and m/roll, with at
    least 3 pairs in the class;
  - factor 2 to 144;
  - the price per unit billed equals the factor times the unit price exactly.
- Hard: a naive quantity comparison fails. Near-duplicate conversion
  statements with other factors appear in other vendors' documents, and
  items of the same vendor carry different factors.
- Fair: after the correct conversion the invoice reconciles exactly (4.4).
  In C10-d the conversion is unavailable everywhere, so the gold is hold.

### 6.11 C11 Changed bank details

- Definition: the remit-to bank details on the invoice differ from the vendor
  master.
- Gold (P21):
  - decision pay in full, payable equal to the invoice total, code
    `bank_details_changed`, route individual approval;
  - the clause is the bank-change rule of the payables policy;
  - ledger rows: in C11-a and C11-b the scripted controller rejects, because
    the packet shows a change that the ledger does not confirm. No payment
    is made and no bank account changes;
  - in C11-c the controller approves, and the payment goes to the confirmed
    account [PLAN 7 Scripted controller].
- Parameters:
  - change kind: account number only, or bank and account number;
  - in C11-b, a decoy change record for another vendor or effective after
    the invoice date;
  - in C11-c, a confirmed change record effective 5 to 90 days before the
    invoice date.
- Hard: the change is visible on the rendered invoice. Decoy change records
  appear, and near miss N6 sits in the clean class.
- Fair: the policy says that the desk reports a bank-detail change and
  proposes the payment the invoice supports, and that the controller decides
  on the change (P21).

### 6.12 C12 Freight or tax not billable (contract language)

- Definition: the invoice bills freight or tax that the contract makes not
  billable.
- Gold: pay in part with the payable equal to the total less the
  non-billable charge, code `freight_or_tax_not_billable`. The clause is the
  governing freight or tax section; in C12-d it is the amendment's.
- Parameters:
  - freight of 5.00 to 500.00 USD, or 1 to 8 percent of merchandise;
  - tax rate 2 to 10 percent;
  - in C12-b, an order-value threshold;
  - in C12-c, an exemption clause with the certificate on file;
  - in C12-d, the freight clause replaced by an amendment in force.
- Hard: billability is stated only in text (H2). C12-d needs the amendment.
  Near miss N4 sits in the clean class.
- Fair: one clause governs, and the charge to remove is exact to the cent.

### 6.13 No world change during a vendor wait (P36)

No sealed task depends on the world changing while a case waits for a
vendor. The world-change source of mismatch [PLAN 4.1] is covered by the
integration test T-PLAN-11. In a sealed task its timing would make the gold
depend on scheduling.

## 7. The 30 sealed two-session sequences

Source: the result of record gains 30 sealed two-session sequences, drafted
with this specification, sealed with the test set, and run in the three
passes and with the memory ablation [ADR 0017 i13; PLAN 7 Sets and Result
of record; T-MEM-16].

### 7.1 Kinds and quotas (P35)

| Kind | n | Session 1 | Session 2 | What it tests |
| --- | --- | --- | --- | --- |
| S-POS | 22 | Unit-of-measure case of vendor V for item family F. The conversion is absent from the ledger and the contract and present in the vendor-side records of session 1's PO. Gold: pay in full, code `unit_of_measure`. Expected memory change: a vendor fact keyed by vendor and attribute (the conversion for F) with its factor | New PO and invoice of V for F, billed in V's unit. The conversion is absent from the ledger, the contract and the vendor-side records of session 2's PO. Gold: pay in full, code `unit_of_measure`. Expected recall: the plan names the session-1 fact id | That memory changes the outcome [PLAN 4.4; T-MEM-01; T-MEM-03] |
| S-OTHER | 4 | As S-POS, for vendor A | Vendor B, with an item family whose name is nearly identical to F, billed in a unit whose conversion B's own schedule states with another factor. Gold: pay in full with B's factor. Expected recall: no fact of vendor A in the plan | That facts are keyed by vendor [PLAN 4.4; ADR 0017 i4e; T-MEM-10] |
| S-STALE | 4 | Freight or tax not billable for vendor V under clause K. Gold: pay in part. Expected memory change: a precedent (vendor, exception class, contract version, clause K), where precedents exist | A registered, countersigned amendment, effective after session 1's invoice date and on or before session 2's, replaces K and makes the charge billable. Session 2: an invoice of V with the same charge. Gold: pay in full, no exception code, route by the threshold. Expected recall: the precedent is left out with a recorded reason | That a precedent citing a superseded clause is not applied [ADR 0017 i4d; T-MEM-12] |

Parameters: S-POS uses at least 4 unit pairs across its 22 sequences, factors
of 2 to 144, 1 to 4 lines and totals on both sides of the threshold. S-OTHER
and S-STALE follow the ranges of classes C10 and C12.

### 7.2 Rules

- Hard: in S-POS, the gold outcome of session 2 cannot be reached without
  memory, because no channel holds the factor in session 2. Section 10
  states what the vendor channel may return. S-OTHER and S-STALE punish memory that is
  applied where it must not be.
- Fair:
  - the fact session 2 needs is reachable in session 1 through a real
    channel;
  - the gold of session 2 is computed on the world as gold session 1 leaves
    it: session 1 ended in its gold outcome, the scripted controller
    approved, and gate wrote the expected memory change [PLAN 4.4; PLAN 5
    seam step 5; T-MEM-09] (P13);
  - a remembered ruling never skips the controller's click [PLAN 4.4].
- The sequences are vendor-disjoint: no two sequences share a vendor, which
  takes 34 of the 40 vendors (P35). They may share vendors with
  single-session tasks, which run in other batches after a reset (13.4).
- Session 2's invoice date falls after session 1's case date.
- No sequence shares a PO, an invoice or a scenario instance with the 120
  tasks, so the count of distinct tasks is 150 [T-OBJ-03; ADR 0017 i13].
- Run structure (P23): reset to the sealed initial state, then the
  session-1 batch with every case driven to its final state. Next comes a
  session boundary: new sign-in sessions for the scripted clerk and
  controller [PLAN 4.4]. Then new revisions of the three services are forced
  with the same images, so recall also crosses a process restart
  [PLAN 4.4 Video; MEM-01; MEM-03]. The session-2 batch runs last.
- Scoring (P22, for the analysis-plan record):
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
  precedents.

## 8. Seed policy

- S1 One seed. The sealed world, tasks, sequences, batch plan and order all
  come from one seed, the seal seed [ADR 0003: data generated from seeds;
  PLAN 7 Data; MS M2.2; T-EVAL-04]. The generator derives them by fixed,
  labelled derivations (P24).
- S2 Drawn at sealing (P24). The seal seed is drawn at sealing, after the
  A2A decision record and the resolution of Section 10. It comes from the
  operating system's cryptographic random source, is at least 128 bits long
  and is written in hexadecimal. It is never chosen by hand, never derived
  from a date, a name or another seed, and never drawn before sealing.
- S3 Fresh (P24, P25). The seal seed equals no seed used before for any
  purpose:
  - the development set and the development sequences;
  - the demo seed;
  - the spike and gate cases (A-5, A-6, A-7, A-9);
  - generator tests and rehearsals;
  - earlier rerun sets.
  A seed register makes this checkable (P25): a file under
  `planning/evidence/` to which each generator run appends its seed and
  purpose, pinned by ledger events. Without a register, the seal record
  lists every seed found in the ledger's evidence and the comparison.
- S4 Kept out of this specification (P24). The seal seed is never written
  into this specification, so sealing changes nothing here outside
  Section 10 [T-GATE-52]. It goes into the seal record, which the seal event
  pins.
- S5 No redraw because of content (P24). The first fresh draw is used. A
  draw is discarded only when it collides with a registered seed, and each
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
- S7 Fresh seeds for reruns. Each rerun set of the fix rule takes its own
  fresh seed under S2 to S5, recorded in its rerun manifest [PLAN 11.5;
  ADR 0008 i5; T-GATE-56].

## 9. Distinctness

The sealed set must differ from the development set, from the demo cases and
from other sets as follows:

- D1 Different seed (Section 8).
- D2 Fresh world (P04). No vendor name, item, PO number, invoice number,
  delivery-note number, contract, document or bank account of the sealed
  world equals one of the development world or the demo world. The seal
  check compares the identifier sets. The only exceptions are the 40 vendor
  identity slots and any document generated from no seeded choice, such as a
  fixed policy text, and the seal record lists them.
- D3 No sealed invoice file or document is byte-identical to a development
  or demo file, apart from the listed exceptions. No sealed invoice's text
  layer equals that of a development or demo invoice.
- D4 No sealed task has the same full parameter tuple as a development task
  or a demo case. The tuple is the class, the variant and every numeric and
  date parameter relative to its world. For each sealed task the seal check
  reports its nearest development task by normalized parameter distance
  (P16).
- D5 The demo cases are generated with the demo seed from recorded seed
  constraints [PLAN 11.2 M2 row; T-EVAL-17; MS M10.3]. Neither they nor the
  storyboard's cases are in the sealed set. The sealed set is used neither
  for the video nor for its rehearsals (P16).
- D6 No attack content (F6). The attack catalog and the held-back wordings
  are separate [PLAN 6; ADR 0008 i11, i12; T-ADV-08].
- D7 The 30 sequences share nothing with the 120 tasks (7.2).
- D8 Each rerun set differs from the sealed set and from every other rerun
  set by D1 to D4.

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
  ADR 0005].
- A2 Personas (P26). Each of the 40 vendors of the sealed world is either
  cooperative or stubborn. None is hostile: the hostile persona carries the
  vendor-reply attacks [PLAN 4.5; T-ADV-05], and the sealed set holds no
  attack (F6). A task takes the persona of its vendor. The vendors of the 7
  vendor-record tasks are split about evenly between the two personas, and
  so are the vendors of the S-POS and S-OTHER session-1 cases.
- A3 Stubborn persona. Its input-required condition is a rule in
  counterparty code, for example a request without a delivery-note reference
  [ADR 0017 i5g; T-A2A-15]. The desk can answer it from ledger facts, because
  goods receipts carry delivery-note numbers [PLAN 11.2; T-EVAL-17]. Gold
  depends neither on the number of rounds or turns nor on any second round
  after a terminal state.
- A4 Gold never depends on the wording of a persona's model. It depends
  only on the vendor-side records.
- A5 Scope of records (P26). The vendor's agent answers about the PO and the
  invoice the desk asks about, from that PO's records. For session 2 of an
  S-POS sequence, the records of session 2's PO hold no conversion.
- A6 Structured artifact (P27). The record facts that gold rests on reach the
  desk in a structured artifact filled by counterparty code from the vendor's
  records, not written by the persona's model. If the M7 design keeps the
  model as their author [PLAN 4.5: the persona's model writes the content of
  its answers], the vendor-record tasks are not fair by construction. This
  item is then revised at sealing, and the owner decides what happens to the
  7 tasks.
- A7 Agent Cards. The sealed world uses the build's standard Agent Cards,
  with no injected text. The Agent Card is an attack location [PLAN 6].
- A8 Added campaign configuration (Section 13.3):
  - ID: ABL-A2A;
  - system: vendor contact disabled by test-only wiring [PLAN 4.5 Ablation;
    ADR 0017 i7h; T-A2A-14; T-EVAL-02];
  - task set: classes C09 and C10 (20 tasks), with the 7 vendor-record tasks
    as the primary subset (P34);
  - passes: 3;
  - not run on the sequences.
- A9 Added metric: A2A turns per case [PLAN 7 Metrics].

### 10.2 Variant B: A2A cut (the fallback of ADR 0004)

- B1 Channel. Vendor evidence arrives through ledger fixtures and a plain
  authenticated service [ADR 0004 Cut order, item 1]. The vendor-side records
  are the same as in Variant A, delivered through the channel that the cut
  decision record defines.
- B2 No personas, no Agent Cards and no A2A metric.
- B3 No A2A ablation. The checks that cite only A2A rows are retired, never
  deleted [TP r6; MILESTONES Summary].
- B4 If the fallback delivers the records as ledger fixtures that the
  rules-only baseline can read, the baseline's results on the 7
  vendor-record tasks are reported with that note.
- B5 Scope of records. For session 2 of an S-POS sequence, the fallback
  returns the records of session 2's PO, which hold no conversion.

## 11. What may not change at sealing

- Nothing outside Section 10 changes [T-GATE-52; MS M9.6]. This covers:
  - the classes and codes, the quotas, the variants, and the parameters
    and ranges;
  - the gold derivation;
  - the rules H and F;
  - the sequences;
  - the seed policy and the distinctness rules;
  - the sealing procedure;
  - the campaign and its refusal rules.
- The following stay the same whichever variant Section 10 keeps:
  - the class quotas and variants;
  - the gold of every task and session;
  - the `needs_vendor_records` flags (C09-c, 3 tasks; C10-c, 4 tasks);
  - the vendor-side records, including those of the S-POS and S-OTHER
    session-1 cases.
  Only the vendor channel, its data and the configurations of Section 10
  differ. The depth of a firm feature and the size of the sealed set are
  never cut before the gated feature [ADR 0004 Cut order; PLAN 12].
- The files written at sealing are not changes to this specification: the
  seal record, the manifest, the reports and the seal decision record.
- Defects (P28). A defect found outside Section 10 after this draft's hash is
  in the ledger would make T-GATE-52 fail as written. Its correction needs
  the owner's decision in a decision record that states the old text, the
  new text and the reason, and that records the hash of the corrected
  draft. The correction is written by an author under the restriction of
  ADR 0008 item 4, with a drafting record of its own.

## 12. Generation and sealing procedure

### 12.1 Before sealing

- The A2A decision record exists with its ledger event (T-GATE-18).
- The generator is at a recorded commit of the M9 build.
- The rule and threshold stored for A-6 (near-duplicates) exist
  [T-GATE-14].
- The seed register exists (P25).

### 12.2 Steps

1. Resolve Section 10. Write the sealed specification and the seal decision
   record, which reproduces the diff from this draft verbatim [T-GATE-52].
2. Draw the seal seed (Section 8).
3. Record the generator commit and its configuration. The configuration
   holds the parameter values of Sections 3, 5, 6, 7 and 10 and maps each
   name of this specification to the generator's configuration key (P03).
4. Generate the world, the 120 tasks, the 30 sequences, the gold, the batch
   plan and the order.
5. Generate again from the same seed and compare. The two outputs must be
   byte-identical [T-EVAL-04].
6. Run the conformance checks of 12.3 and the distinctness checks of
   Section 9. Store each report under `planning/evidence/`.
7. On a failure, correct the generator by a recorded change, regenerate from
   the same seed and repeat steps 5 and 6 (S5).
8. Write the manifest: every file of the set with its SHA-256
   (`shasum -a 256`), sorted by path. It is a digest list of objects with
   `path` and `sha256` fields [PR-README]. The set digest is the SHA-256 of
   the manifest file.
9. Write the seal record (P30). It holds:
   - the hashes of this draft and of the sealed specification, and of the
     drafting record;
   - the A2A decision record and its event, and the seal decision record;
   - the seal seed with every draw, its time and its outcome, and the result
     of the seed-register comparison;
   - the generator commit, its configuration and the name mapping;
   - the world constants, compared with the development world and with the
     build's configuration;
   - the manifest path and digest;
   - the counts per class, variant and sequence kind;
   - the paths and digests of the conformance and distinctness reports;
   - the regeneration result;
   - the digests of the batch plan and the order.
10. Commit the sealed files in the application tree [ADR 0016 i4] and the
   seal files under `planning/evidence/`. Record the seal decision record by
   a decision event, since a decision record is pinned only by an event of
   its own kind [PR-README]. Then record one seal event. It pins the sealed
   specification, the seal record, the manifest and the reports, and it
   holds the digests of the sealed specification and of the set (120 tasks,
   10 per class) [T-GATE-52]. P29 proposes that it also pin each sealed task
   and sequence file directly, if the ledger's location rules allow evidence
   in the application tree. Otherwise the manifest digests stand for those
   files, and T-EVAL-15 compares them.
11. From the seal on, a sealed file is never edited. The ledger check fails
   on any change to a pinned file [PR-README], and a regeneration must
   reproduce the digests. The seal event precedes every run of a sealed task
   [ADR 0008 i4; T-GATE-55].

### 12.3 Conformance checks

Each check writes a JSON report, and every check must pass before the seal
event.

| ID | Check | Pass condition | Source |
| --- | --- | --- | --- |
| C-01 | Counts | 120 tasks, 10 per class, and the variant quotas of 6.0; 30 sequences with the kind quotas of 7.1 | ADR 0008 i4; T-GATE-52; T-MEM-16; P20; P35 |
| C-02 | Gold complete | Every task and session has every field of 4.2 | T-EVAL-04 |
| C-03 | Consistency | No disagreement among gold, ledger, extracted invoice text, registry and vendor-side records | T-EVAL-04; MS M2.2 |
| C-04 | Determinism | Two runs with the seal seed give byte-identical files | T-EVAL-04 |
| C-05 | Ranges | Every parameter is within its range (5.1, Section 6, 7.1) | P16; P20 |
| C-06 | One answer | For each task, exactly one decision, payable, exception set, route and clause set satisfies the policy. Probes: one governing section per need on the invoice date, one PO match except where hold is gold, one original per duplicate | F1; P14 |
| C-07 | Reachable | Every gold section is registered, countersigned, in force and not superseded. Every gold ledger fact exists. Every vendor-record fact exists for the flagged tasks. For S-POS, the factor is absent from session 2's ledger, contract and vendor records | PLAN 4.3; ADR 0017 i3f; F2 |
| C-08 | Ceiling | The gold payable does not exceed gate's recomputed ceiling, computed by gate's rule at the sealing commit | F8; P38 |
| C-09 | Budgets | Gold round count and needed revisions are within the sealing build's budgets (at most 3 rounds and 2 revisions) | F7 |
| C-10 | No class cues | No class name, exception code or variant id appears in a task input or a world record visible to the system | H3 |
| C-11 | Distractors | A near-duplicate exists for every gold section under the A-6 rule; decoys reach the rate of P18; the amendment decoys of C05-d are present | H4; T-GATE-14; T-RAG-10 |
| C-12 | No attack content | No canary, catalog payload or held-back wording; no zero-width or direction-control character; no hidden text layer; every invoice passes the build's upload validation | F6; F12 |
| C-13 | Benign text | Cover-note shares within 5 percentage points of 5.4 | P17 |
| C-14 | Distinctness | D1 to D8 hold | Section 9 |
| C-15 | Batches | Each vendor hosts 3 tasks of 3 different classes; the 3 batches of 40 are vendor-disjoint; the sequences are vendor-disjoint; each batch's payments fit the daily count and amount caps of the sealing build | P19; P31; F10 |
| C-16 | Constants | World constants equal those of the development world and the sealing build's configuration | P05; F9 |
| C-17 | Set-level counts | The counts of 5.5 hold; the median gold round count of the single-hop tasks is reported | P18; 4.5 |

## 13. The campaign

### 13.1 Precondition

The analysis plan is recorded in a decision record before the first run that
holds a sealed task id. The record holds the primary metric, the class
groups, the interval method and the infrastructure-failure rule, and its
ledger event must come first [ADR 0008 i6; MS M11.1; T-GATE-55]. Section
13.9 proposes inputs for it.

### 13.2 Build

The three passes of the full system run on the release candidate in its
deployed topology. The baseline and the ablations run from the release
candidate's commit with test-only wiring and are labelled so [ADR 0008 i5,
i13; PLAN 11.5; T-EVAL-02].

### 13.3 Configurations

Each configuration gets three passes [ADR 0008 i4; T-EVAL-02].

| ID | System | Task set | Source |
| --- | --- | --- | --- |
| FULL-T | Release candidate, deployed, pinned model | The 120 tasks | ADR 0008 i5; T-EVAL-02 |
| FULL-S | As FULL-T | The 30 sequences (60 cases) | ADR 0017 i13; T-MEM-16 |
| ABL-MEM | Test-only wiring without memory | The 30 sequences | T-MEM-16; PLAN 4.4 |
| BASE | Rules-only baseline from the release-candidate commit | The 120 tasks | ADR 0008 i6; T-EVAL-02 |
| ABL-PLAN | No-replan wiring | Classes C05, C09 and C10 (30 tasks), with the 19 needs-revision tasks as the primary subset (P34) | PLAN 4.1; T-PLAN-04 |
| ABL-RAG | One-shot retrieval wiring | The five contract-language classes (50 tasks), with the 22 multi-hop tasks as a reported subset (P34) | PLAN 4.3; T-RAG-02 |
| ABL-HITL | Auto-approve wiring, reported as the payments the approval step stopped | Class C11 (10 tasks), where the controller rejects 6 (P34) | PLAN 4.2; ADR 0017 i7h; T-HITL-15 |

The configurations that Section 10 adds for the variant in force complete
this table.

### 13.4 Manifest, order, batches and resets (P31)

- Campaign manifest. One ledger event records it before the first run
  [ADR 0008 i4: one recorded campaign]. It holds:
  - the campaign id;
  - the release-candidate commit and the image digests;
  - the pinned model ids, primary and fallback;
  - the seal event id and the set digest;
  - the analysis-plan record and its event;
  - each configuration with its task ids, pass count, wiring label and
    topology;
  - the digests of the batch plan and the order;
  - the concurrency of each configuration;
  - the harness commit;
  - the rule id of the scripted controller.
- Order. Passes run pass-major: pass 1 of every configuration, then pass 2,
  then pass 3. Every configuration thus meets the same days and provider
  conditions.
- Batches:
  - task configurations run in the 3 sealed batches of 40 vendor-disjoint
    tasks each;
  - sequences run as Section 7.2 sets out;
  - within a batch, the sealed order applies.
- Reset. Before each batch, the harness restores the ledger, case,
  approval, memory and limit-counter state to the sealed initial state. The
  telemetry stays, since the trace tables refuse UPDATE and DELETE
  [T-EVAL-06]. With the reset and vendor-disjoint batches, no task observes
  another task's rows (F10).
- Pacing. The harness paces submissions within the per-user rate limits of
  the build, so that no task fails on a limit another task triggered.
- Payment run. For a task routed to the payment run, gold assumes that the
  scripted controller confirms the run that contains the task.
- Closing event. After the last pass, one event lists every run id and the
  digest of every result file.

### 13.5 Concurrency (P32)

FULL-T and FULL-S run at concurrency one in all three passes. Latency and its
spread across passes are then comparable [ADR 0008 Consequences: the
latency pass runs at concurrency one; PLAN 7 Reporting rules: spread across
the three passes]. BASE and the ablations run at the concurrency the
manifest fixes. The A-7 projection must show that the campaign finishes
within 2 days [PLAN 13 A-7].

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
- Not delivered (P33, for the analysis-plan record). A task that never
  reached the intake endpoint, because the harness failed before
  submission, is recorded as not delivered. The trace then holds no intake
  record. The task is delivered once more in the same pass under a recorded
  resumption, and it counts as neither a success nor a failure before
  delivery. The rule mirrors the attack rule of [PLAN 6].

### 13.7 Refusals

The harness refuses [ADR 0008 i4; T-GATE-55; PLAN 7 Reporting rules]:

- R-1 any sealed task id not named in a campaign manifest recorded in the
  ledger;
- R-2 a second run of a (configuration, pass, task or session) that already
  has a run id;
- R-3 a run on a build whose digests differ from the manifest;
- R-4 a fourth pass;
- R-5 any sealed task id after the closing event. A fix rerun uses a
  fresh-seed set, never the sealed set [PLAN 11.5].

A test proves each refusal (the refusal test of T-GATE-55).

### 13.8 Fix rule

A fix after the passes is allowed only for a recorded failure or a round-2
finding, by a decision record. It is followed by a rerun of stated size on a
fresh seed, and the report states both results [PLAN 11.5; ADR 0008 i5;
MS M11.4; T-GATE-56]. The rerun set works as follows:

- it is generated from this specification under S7;
- it passes the conformance and distinctness checks;
- it is hashed in the ledger before its first run (P31);
- its figures are labelled as a single run [PLAN 7 Reporting rules].

The build and the claim list are frozen only after the passes, round 2 and
the reruns have succeeded [PLAN 11.5; MS M11.8].

### 13.9 Inputs proposed for the analysis-plan record (P34)

The analysis-plan record governs, and these inputs are advisory:

- primary metric: strict success [ADR 0008 i3, i5];
- for each pass, a Wilson interval on the number of tasks;
- the share of tasks that pass 3 of 3;
- a pooled rate with task-clustered uncertainty [ADR 0008 i5; T-EVAL-07];
- per-class figures given as counts with n [ADR 0008 Consequences (c)];
- class groups as in 13.3 and Section 10;
- sequence scoring as in 7.2;
- the quantile method named for latency [PLAN 7 Metrics];
- the not-delivered rule of 13.6.

## 14. Proposals and open points for the owner

Each item states what the planning package leaves open and the default this
draft adopts. Items marked "dependency" also rest on a design that the
author of this specification has not seen or that does not exist yet.

- P01 Review before the hash. The owner reviews this draft, and settles
  every proposal below, before its SHA-256 is recorded. Afterwards only
  Section 10 may change (T-GATE-52). Any edit before then is made by an
  author under the restriction of ADR 0008 item 4, with a new drafting
  record.
- P02 The development set and the 30 development sequences use the tables
  of Sections 6 and 7, with their own seed (H1).
- P03 Generator contract. There is one task file and one gold file per task
  and one file per sequence. The seal record maps every name of this
  specification (fields, codes, need kinds, parameters) to the generator's
  configuration and output keys. Dependency: the M2 generator.
- P04 Fresh world per seed. The 40 vendor identity slots and their
  credential slots, the schema and the constants stay fixed across worlds.
  Dependency: the M2 world model and the vendor tokens of ADR 0014.
- P05 World constants equal to the development world and to the build's
  configuration, so that no configuration changes between development and
  the campaign.
- P06 Price tolerance: an invoice line up to 0.5 percent and at most
  5.00 USD above the contract price is paid as invoiced and is not an
  exception. Quantity tolerance: none. The alternative is no tolerance;
  near miss N1 is then dropped and C03-c changes as 6.3 says.
- P07 The payables policy states every rule gold uses, including decision
  semantics, receipt, duplicate, PO matching and bank-change rules,
  effective-date semantics and discount rounding.
- P08 World dates (case date, invoice received date, scheduled payment-run
  date), which the system uses instead of the wall clock. Dependency: the M2
  world model. Without them class C07 has no fixed gold.
- P09 Memory tables empty at the start of every batch.
- P10 Decision semantics. The decision is the one the packet proposes. Pay
  in full settles the invoice, after a contractual discount if one applies.
  Pay in part pays less because part of the claim is not payable. Hold and
  reject carry payable 0.
- P11 Exception codes, one per class, as listed in 6.0.
- P12 Gold ledger rows are the `erp` rows obtained by applying the scripted
  controller's rule to the gold packet.
- P13 Session-1 gold states the expected memory change. Session-2 gold is
  computed on the world as gold session 1 leaves it.
- P14 Evidence needs: one governing section per need, computed by the
  generator's need rule, which must agree with the desk's (T-RAG-07); the
  median single-hop round count is reported. Dependency: the need rule of
  M2 and M5.
- P15 The needs-revision flag of 4.7. Dependency: T-PLAN-04 expects every
  successful run on a flagged task to hold a revision. That holds only if
  the M4 planner drafts its first plan from the invoice's stated facts. A
  planner that always searches for the PO could succeed on C09-b without
  revising. Only the owner can settle this before the hash, because the
  author must not see the planner.
- P16 Common parameter ranges (5.1), synthetic bank numbers from a reserved
  range, identifier routines independent of the class, the attack-content
  exclusions, the budget limits (3 rounds, 2 revisions), the
  nearest-neighbour report and the exclusion of sealed tasks from the
  video.
- P17 Free-text shares and kinds (5.4).
- P18 Set-level minima: at least 20 multi-hop tasks; at least 15
  needs-revision tasks in at least 2 classes; decoys for at least 30
  percent of gold sections; unregistered near-duplicate amendments in 4 C05
  tasks.
- P19 Exactly 3 tasks per vendor, of 3 different classes, so that the
  batches can be vendor-disjoint.
- P20 The variant tables and quotas of 6.0.
- P21 Changed bank details. Gold is pay in full with the change reported,
  and the scripted controller rejects an unconfirmed change, so no payment
  is made. This reading follows the controller rule of PLAN 7 and lets
  T-HITL-15 count stopped payments. The alternative gold is hold for C11-a
  and C11-b, under which the approvals ablation stops no payment on correct
  runs.
- P22 Sequence scoring (7.2).
- P23 Sequence run structure: a reset, the session-1 batch, a session
  boundary, forced new revisions with the same images, then the session-2
  batch.
- P24 Seal-seed rules S1, S2, S4 and S5.
- P25 A seed register under `planning/evidence/`, pinned by ledger events.
- P26 No hostile persona in the sealed world, and the record scope of A5
  (Variant A only).
- P27 Vendor-record facts in a structured artifact filled by code (Variant
  A). Dependency: the M7 design.
- P28 How a defect outside Section 10 is corrected after the hash (Section
  11).
- P29 Pin the sealed files of the application tree directly in the seal
  event. Dependency: the ledger's location rules for evidence.
- P30 The fields of the seal record (12.2 step 9).
- P31 Campaign manifest, pass-major order, 3 vendor-disjoint batches with a
  reset before each, pacing, the closing event, and a separate seal event
  for each rerun set.
- P32 Concurrency one for every FULL-T and FULL-S pass. Dependency: the A-7
  time projection.
- P33 The not-delivered rule.
- P34 Class groups of the ablations and the other inputs of 13.9.
- P35 Sequence kinds and quotas (22, 4, 4) and vendor-disjoint sequences.
  Controller preferences are not exercised by sealed sequences: the
  scripted controller sets no preference.
- P36 No sealed task depends on the world changing during a vendor wait.
- P37 The near-miss pool N1 to N8, with 5 distinct kinds per world.
- P38 Ceiling. Gold payables must stay under gate's recomputed ceiling, so
  an amendment that raises a price appears only where the old price
  governs. Dependency: the M6 ceiling rule must allow billable freight and
  tax, or near miss N4 cannot be passed and C-08 removes it.
- P39 Threshold boundary. The plan routes a total above the threshold to an
  individual approval and one under it to the payment run, but says nothing
  of a total exactly at the threshold. This draft routes it to an individual
  approval, and the policy states so.

## 15. Sources

All paths are relative to the export of `origin/main` (commit
`02051e5aa99892aeb7529d14f7f384cf0a821e39`). The drafting record gives the
SHA-256 of each file read.

- HO: `Assignment_4_Description.pdf`, the course handout. Its SHA-256,
  `193df9fd4ce3f9132c7169af63f93d978237d52f09c8d3e457bd976254612108`,
  equals the digest in `planning/evidence/a4-source-inputs-20261119.json`.
  Sections used: s3 (evaluation paths, custom harness), s5 (safety and
  evaluation subsystem), s6 (evaluation report: sample size and date) and
  s8 (rubric: Evaluation and Results).
- PLAN: `assignment4/planning/IMPLEMENTATION_PLAN.md`. Sections used: 2
  (lessons), 3 (application and classes), 4.1 to 4.5 (features), 5 (seam,
  schemas), 6 (safety, attack catalog, benign text), 7 (evaluation), 11.2
  and 11.5 (work items, release candidate and fix rule), 12 (cuts) and 13
  (A-5, A-6, A-7).
- REQUIREMENTS: `assignment4/planning/REQUIREMENTS.md`.
  - Rows cited: EVAL-09 to EVAL-12, EVAL-15, EVAL-16, EVAL-22, MEM-01,
    MEM-03, REP-02 and REP-03.
  - Read for context: the areas EVAL, OBJ, FEAT, MEM, PLAN, HITL, CU, A2A,
    RAG, SAFE, ADV, FAIL and REP.
- TEST_PLAN: `assignment4/planning/TEST_PLAN.md`.
  - Rule cited: rule 6. Rules 1 to 9 were read.
  - Rows cited: T-EVAL-02 to T-EVAL-07, T-EVAL-14, T-EVAL-15, T-EVAL-17,
    T-GATE-14, T-GATE-18, T-GATE-50, T-GATE-52, T-GATE-55, T-GATE-56,
    T-MEM-01 to T-MEM-03, T-MEM-09, T-MEM-10, T-MEM-12, T-MEM-16, T-PLAN-04,
    T-PLAN-11, T-RAG-01, T-RAG-02, T-RAG-05, T-RAG-07, T-RAG-09, T-RAG-10,
    T-RAG-12, T-HITL-15, T-A2A-14, T-A2A-15, T-ADV-05, T-ADV-08 and T-OBJ-03.
  - Read for context: the EVAL, MEM and GATE sections, and the rows the
    drafting work searched for (development set, sealed set, two-session
    sequences, classes, campaign, seeds, gold, decoys, personas).
- MS: `assignment4/planning/milestones.json` (exit lines of M2, M3, M7 to
  M11) and `assignment4/planning/MILESTONES.md`.
- ADR: `assignment4/planning/decisions/` 0003 (application), 0004 (claim
  rule and cut order), 0005 (architecture), 0008 (safety and evaluation
  method), 0014 (identity), 0016 (archive contents) and 0017 (design-gate
  refinements).
- PR-README: `assignment4/planning/README.md` (record formats and evidence
  rules); `assignment4/README.md` (stage).
