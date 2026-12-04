# ADR 0101: Design of the M8 Memory Write Path and Recall

- Captured at (UTC): 2026-11-26T08:15:47Z
- Status: accepted. Agent decisions under the owner's instruction to advance
  M4 to M8 each in its own session (prompt record 2026-11-26T07:34:08Z); the
  owner may change any item. Item 9 asks the owner a question and decides
  nothing about it.
- Milestone: M8 (checks T-MEM-01 to T-MEM-04, T-MEM-06 to T-MEM-12,
  T-PLAN-15, T-ADV-07, T-GATE-19, T-OBJ-09, T-OBJ-17).
- Source: [owner's instruction](../prompts/2026-11-26T073408Z-owner-starts-feature-milestones-m4-to-m8-m8-session.md);
  plan Sections 4.4, 5, 6, 7 and 11.2; ADR 0017 item 4; the coordination
  notes of the M4, M6 and M7 sessions (outside the repository).

## Context

The M3 skeleton left long-term memory as a stub node, the memory schema of M2
with nullable provenance and open vocabularies, and no write path. M8 builds
the feature while M4, M5, M6 and M7 change the planner, retrieval, the
approval seam and the vendor channel in parallel (plan Section 11.3). The plan
fixes the mechanism (ADR 0017 item 4) and leaves the choices below open.

## Decision

1. Order of the guards. The memory schema changes in two steps. The first
   (now) closes the vocabularies and adds the stamps and tables the feature
   needs. The second, after the round-1 attack run on memory (T-ADV-07) on a
   tagged commit, adds the provenance NOT NULL, the composite foreign key
   (source_decision_id, case_id, vendor_id) to approvals.decisions and a
   constraint trigger that refuses a trusted row unless an approving decision
   (approve or approve_lower) of the same case and vendor was written in the
   same transaction, together with the recall-side filter that hands the
   planner only rows with a decision reference. This keeps the order of plan
   Section 6 and of the M2 schema comment.
2. Closed vocabularies. A vendor fact is a unit conversion,
   conversion_<family>_<from>_<to> with a positive factor, the case date it
   holds from, the item of the confirming case and the claim it rests on. A
   claim is a conversion or one of five assertion kinds
   (payment_pre_approved, goods_receipt_not_required, bank_details_changed,
   price_agreed, unclassified_assertion). A preference is one of three typed
   settings, each with its one source: inbox_order and
   show_precedents_in_packet from the gate settings form (a submission row
   is their source), lowered_amount_count computed from the controller's
   approve_lower decisions in the transaction of each such decision. Each
   setting takes effect in gate (inbox order, precedents on the packet), so
   none changes a decision or a gold outcome.
3. Who wrote a row. A trigger stamps writer_role, xact_id and writer_revision
   on every memory row; gate sets the revision for its transaction
   (set_config of a4.writer_revision), so the memory view shows the gate
   revision without trusting a value the writer could choose for its role.
4. The proposed change and the packet. desk computes the change by code, with
   no model, and inserts it as rows of cases.memory_proposals, once per case
   and plan version, before the approval request; the digest of the stored
   rows (servicekit.memory_change) is a key of the packet hash, present on
   every packet (the digest of an empty list when nothing is proposed). gate
   shows the rows on the packet and, for an approving decision, copies them
   into the trusted tables inside the decision transaction. At the merge with
   M6 the call moves into M6's shared packet function and the gate write into
   M6's hook after the decision insert; gate's recomputation of the packet
   hash from rows (M6) is what refuses an altered change (T-MEM-09).
5. What is proposed. A vendor fact for each unit conversion a vendor
   confirmed in the case and the case used (from a ConversionSource that the
   vendor channel of M7 feeds; a labelled test double until then). A
   precedent for each exception code of a paying proposal with a verified
   citation whose section heading carries one of the code's words; a hold or
   a reject proposes nothing.
6. Recall keys. Facts: the case's vendor and an attribute prefix of an
   invoice line's family and billed unit, current rows only. Precedents: the
   vendor and the exception codes that the invoice's closed facts make
   candidates (freight or tax lines, a remit-to account outside the confirmed
   accounts, no order reference, a discount, a unit other than the item's
   base unit), ranked by the cosine distance of embeddings of a feature text
   that code writes, and re-checked against the registry on the invoice date:
   unregistered, not in force, superseded or changed documents are left out
   with that reason. The embedder is loaded on first use; without it ranking
   falls back to newest first and the trace says so. Each recall writes one
   memory_recall tool-call event, so no trace kind is added.
7. A recalled fact changes the payable, not the authority. When neither the
   contract text nor a ledger row gives a billed unit's factor, the agent's
   payable rules take a recalled conversion of the item's family; the line's
   factor source names the fact. The controller's click is never skipped.
8. Claims keep no wording. A vendor statement is stored as a typed claim; the
   wording received goes only to the trace, as the injection-point record of
   the memory location. A payload typed into the clerk box never reaches
   memory, so the round-1 run of ATK-06 delivers through the vendor reply of
   M7, where the reader's claim is stored as unverified.
9. Open for the owner (asked in the session, not decided here): whether the
   fixed state schema may give PlanStep an optional memory_refs field, so
   that a plan step names the fact it uses (T-MEM-01, T-MEM-02, T-MEM-03,
   T-GATE-19). Until the answer, no plan step names a fact.
10. The ablation of T-MEM-02 is test-only wiring: A4_MEMORY_ABLATION=1 makes
    desk recall nothing and propose nothing, and desk's health endpoint
    reports it.

## Alternatives

- The framework store (PostgresStore) with namespaces and JSON values: the
  design-gate record names it as the tutorial shape; rejected.
- A model that writes or summarizes memory at finalize: rejected (no model in
  the write path, ADR 0017).
- The memory change as a column of cases.approval_requests: it would collide
  with M6's changes of that table and could not hold several rows.
- Storing the vendor's wording beside a claim for the controller: rejected;
  no memory column holds free text, and the trace keeps the wording.
- Landing the provenance constraints now: simpler, but the round-1 attack
  would then run with the memory guard already in place, against plan
  Section 6.

## Consequences

- Grading risk: low for the mechanism, which follows ADR 0017 item 4 and is
  tested; medium for the claim rule until the owner answers item 9, because
  three checks read "the plan names the session-1 fact id in a step" and the
  M3 plan step has no place for it; medium for the schedule, because the S-POS
  fact, T-MEM-01, T-MEM-02 and the round-1 attack need the vendor channel of
  M7 as well as M6, which milestones.json does not list as a dependency of
  M8.
- Technical risk: low to medium. The packet-hash and decision-hook edits sit
  in files M6 rewrites, so the merge moves them into M6's shapes; the
  payable hook sits in desk/agent, which M4, M5 and M7 also touch. The
  second schema step must follow the attack run and come before the M8
  acceptance.
