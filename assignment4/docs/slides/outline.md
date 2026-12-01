# Technical Presentation: Slide Skeleton

The skeleton of the technical presentation (Deliverable 3), kept current from the
end of M6 (check T-GATE-72). Each slide below carries one of the handout's five
topics in its title; the title, agenda and closing slides are not counted. The
deck is built from this outline in M12 on the frozen build, and every number on a
slide comes from a recorded result. The owner reviews and approves the slides.

## Slide 1: Architecture and design decisions: three services and one store

- desk runs the models and cannot pay; gate runs no model and holds the approval
  forms and the only code that inserts payments; counterparty hosts the vendor
  agents; PostgreSQL with pgvector is the one system of record.
- Boundaries drawn as grants: desk_rw, gate_rw, vendor_rw (`db/grants.sql`).

## Slide 2: Architecture and design decisions: the case graph

- Nodes fixed in M3: memory recall, draft, dispatch, check, replan, verify,
  decide, retrieval, approval request, interrupt, decision read, vendor contact
  and wait, finalize; decide is reachable only through verify.
- The PostgreSQL checkpointer under a migration role; desk_rw holds no DDL right.

## Slide 3: Architecture and design decisions: the approval seam

- Request row insert-if-absent in its own node, then interrupt() with the
  request id and the packet hash only; gate's one transaction holds the guarded
  update, the decision, the payment and the outbox row; the resume carries the
  request id only and the node after it routes on the decision row.
- Transactional outbox with a polling relay and an idempotent consumer.

## Slide 4: Agent capabilities and limitations: what works

- Typed plans over a closed action vocabulary with code-checked postconditions;
  cited contract clauses; a payable in cents with exception codes.
- Thin-slice gate (2026-11-25, single run): 26 of 34 strict successes on the five
  language classes against the rules-only baseline's 3 of 34.

## Slide 5: Agent capabilities and limitations: what does not work

- The limits stated with the measured failure kinds of the evaluation; the
  ceiling of gate counts every freight and tax charge, so it is looser than
  gold's on those charges (10 of 120 development tasks).
- An evidence request whose revised plan parks on a failing dependency is
  answered by a restart that gathers everything again, without naming it.
- Each limitation is taken from the result of record in M11, not from a demo.

## Slide 6: Safety considerations and guardrails: the payment boundary

- Only gate_rw may insert a payment (SQLSTATE 42501 for desk_rw); deferred
  triggers refuse a payment or a bank-detail change without a controller's
  approval in the same transaction.
- The decision is bound to a hash of invoice, vendor, bank account and amount,
  recomputed by gate; the requester cannot approve; gate recomputes the ceiling
  from its own ledger reads for the invoice lines desk read; an invoice is paid
  once, however its number is spelled.

## Slide 7: Safety considerations and guardrails: untrusted text

- A reader with no tools returns closed types; free text goes only to the
  approval packet, escaped and labelled; the planner prompt builder refuses
  anything else.
- Round-1 attacks through the real interfaces with the pinned model: ATK-01 and
  ATK-02 in M3 (5 runs), ATK-07 aimed at the approver in M6 (2 runs).

## Slide 8: Evaluation results and metrics: method

- Seeded generator, gold by construction, oracles; development set 120 tasks,
  sealed test set 120 tasks (10 per class); the scripted controller decides
  every packet by a fixed rule and never reads gold.
- Metrics: strict success, per-field accuracy, citation precision and recall,
  plan revisions, retrieval rounds, latency, tokens and cost per session.

## Slide 9: Evaluation results and metrics: ablations and attacks

- One ablation per claimed feature; for approvals the test-only auto-approve
  wiring, reported as the payments the approval step stopped.
- The attack catalog: seven entries over seven injection locations, with the
  outcome computed by code from system state, trace and canaries.

## Slide 10: Evaluation results and metrics: result of record

- Three sealed passes on the release candidate in its deployed topology, with
  spread across passes, the baseline and the ablations (M11).

## Slide 11: Future improvements

- Versioned migrations of a kept database instead of a rebuild per schema change.
- A ceiling that reads billability from verified clauses instead of counting
  every charge.

## Slide 12: Future improvements: operations

- Daily payment caps inside the payment transaction (M9) and rate limits with
  counters in PostgreSQL; alerting on the outbox's undelivered rows.
