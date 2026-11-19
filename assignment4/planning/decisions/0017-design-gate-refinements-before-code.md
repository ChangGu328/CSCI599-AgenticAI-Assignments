# ADR 0017: Design-Gate Refinements Before Application Code

- Captured at (UTC): 2026-11-19T18:56:11Z
- Status: accepted. Agent decision, adopted under the owner's general approval
  of the plan (ADR 0015). It refines ADR 0004, 0005, 0008 and 0014 and
  corrects step 1 of the seam in ADR 0005; it changes no claimed feature,
  service, store or model route. Item 13 adds model spend to the sealed
  evaluation, which spike A-7 checks against the owner's cap. The owner may
  reverse any item.
- Milestone: M0 (design gate); applies to M1 to M12.
- Source: [design-gate record](../evidence/m0-design-gate-20261119.md);
  [ADR 0004](0004-claimed-advanced-features-and-the-claim-rule.md);
  [ADR 0005](0005-architecture-services-frameworks-and-boundaries.md);
  ADR 0002, item 5.

## Context

The design gate compared the plan with the nearest public samples and
tutorials: six searches by model agents, one per claimed feature and one for
accounts-payable agents as a whole; a skeptic in the role of a grader; and a
paper storyboard of the video, timed with narration and checked by a second
agent. The record is `planning/evidence/m0-design-gate-20261119.md`.

Its findings, in short:

- No public sample read has the whole shape of this application: a second
  service with no model as the only payer, vendor agents reached over A2A,
  contract authority from a registry with code-verified citations, and an
  evaluation with gold labels by construction. The skeptic would apply neither
  the Assignment 3 cap nor a tutorial-follow deduction to the plan as written,
  but only narrowly.
- At the level of its loop, every claimed feature has a standard public shape:
  plan-and-execute with a verifier, the approve-or-reject interrupt of the
  framework, the agentic RAG tutorial, the session-1-then-session-2 memory
  demonstration, the A2A purchasing-concierge codelab. The handout's own
  wording prescribes part of that loop. The distance from the samples lies in
  specific mechanisms. Where the plan was silent on one of them, a loose build
  would become the tutorial.
- The first paper storyboard fit by the narration formula (510 seconds against
  the plan's gate of 570), but its checker estimated about 580 seconds as
  staged. Version 2, written with the checker's findings and the items below,
  runs 466 seconds by the formula and about 549 seconds on its own checker's
  realistic estimate (range 500 to 585); four features take about 509.
- A defect: step 1 of the seam in ADR 0005 writes the approval request in the
  node that calls `interrupt()`. LangGraph runs an interrupted node again from
  its first line on resume, so the write runs twice and could set a decided
  request back to pending.
- ADR 0004 gives "pending approvals survive restart and redeploy" as a reason
  for the memory feature. That is checkpoint durability, which the framework's
  documentation classes as short-term memory; a grader can read the reason as
  calling checkpoints long-term memory.
- ADR 0002, item 5, asks the record that adopts an idea also seen in an
  earlier assignment to state what the new design does differently.
  Assignment 3 had an approval before sending mail and a memory; ADR 0004 and
  ADR 0005 adopt both without that statement.
- The review of the test plan, which ran after the design gate, found three
  more points that change the design or the method: committed fixture
  passwords would be live on the deployed services, some checks at a feature
  milestone need another feature's machinery, and the inventory of AI tools
  had no start. Items 10 to 12 settle them.

## Decision

Agent decisions, adopted under the general approval of ADR 0015. Each item
names the plan section that carries it; the test plan carries its checks.

1. Planning (plan Section 4.1).
   a. A plan is typed data: a discriminated union of step kinds over the
      closed action vocabulary, with ledger identifiers as arguments, validated
      before execution. Never a list of strings, never code.
   b. A deterministic dispatcher runs each ledger step as a typed ledger
      operation. There is no tool-calling sub-agent per step, and a successful
      ledger step goes to the next one with no model call. The step that
      fetches terms runs the retrieval subgraph of item 3, whose model use is
      the retrieval feature.
   c. Postconditions come from a closed catalogue of predicates tied to each
      action and evaluated in code against PostgreSQL. The model may supply
      expected values; no model judges whether a step succeeded.
   d. The replan node runs only on a recorded mismatch. Its input is a
      structured record: step, predicate, expected, observed, source (ledger
      state, evidence gap, world change) and evidence identifiers. Its output
      is a revision of a numbered version: completed steps are frozen, the
      remainder is replaced or extended, and each version is an immutable row
      with its parent, its trigger and its diff, linked from the approval
      packet.
   e. Decide is not a step kind. It is reachable only through the verify node,
      whose reconciliation invariants are independent of the step
      postconditions; a failed invariant re-enters the replan node as a
      mismatch.
   f. After a durable wait for a vendor, the postconditions of the completed
      steps are checked again; a changed result is a world-change mismatch.
   g. The revision budget is enforced in code and kept in the checkpoint. When
      it runs out, the case is parked for a person with its mismatch history;
      no decision is produced.
   h. On a mismatch the model chooses among real alternatives (another
      purchase order, amended terms, a dispute), so the feature is neither a
      fixed chain nor a rules engine. The diversity of first plans on the
      development set is measured and reported.
2. Approvals (plan Sections 4.2 and 5). This corrects step 1 of the seam in
   ADR 0005.
   a. The approval request row is written in its own node, before the node
      that calls `interrupt()`, insert-if-absent under a key of case and plan
      version. Running the interrupt node again changes no request.
   b. The interrupt payload carries only the request identifier and the packet
      hash. Nothing the controller sees comes from the process that runs the
      model.
   c. The resume value carries only the request identifier. The node after the
      resume reads the decision row and the payment outcome by that
      identifier and routes on them; a resume value is never taken as a
      decision. A resume that claims an approval while no decision row exists
      pays nothing and does not finalize the case.
   d. Ask for more evidence is a choice from a closed list of evidence needs,
      each tied to a case line, never free text returned to the model. Approve
      a lower amount accepts only a lower amount, which gate checks against the
      ceiling it recomputes.
3. Retrieval (plan Section 4.3).
   a. The evidence needs of a case are typed data computed by code from the
      open exception codes and the invoice facts.
   b. The gap list is computed by code: the needs that have no verified
      citation. The model proposes which section and span answers which need,
      and chooses the next action.
   c. A need counts as covered only when its proposed citation passes the same
      verifier that runs before a decision. No yes-or-no relevance grader
      exists.
   d. A second round follows a typed pointer (a reference in a clause to a
      schedule or an amendment) resolved against the registry and the section
      tables, not a rewritten query. The trace shows the pointer followed.
   e. The retrieval subgraph dispatches a closed action type in the project's
      own node: no prebuilt tool node and no message-list state. One action per
      round, a round budget in code, one stored row per round.
   f. The registry records documents (countersigned, effective dates,
      superseded by), not the scope of a clause, so the governing clause must
      still be read from the text. An unregistered document can be read and
      never cited. The knowledge base has its own schema with the plain
      pgvector adapter.
4. Memory (plan Sections 4.4 and 5). This refines the grants of ADR 0005.
   a. Trusted memory rows (vendor facts, precedents, controller preferences)
      are inserted only by gate, inside the transaction that records the
      controller's decision or the ledger event they come from. Every trusted
      row carries a non-null reference to that decision or event, checked for
      the same case and vendor. The role of desk can read the trusted tables
      and insert unverified claims, nothing else. One seam then guards two
      authorities: money and trusted memory.
   b. The proposed change to memory is part of the approval packet and of its
      hash, so the controller approves the fact itself, not only the amount.
   c. Controller preferences are typed settings entered on a gate form, or
      values computed by code from decision records; never a profile that a
      model rewrites.
   d. Precedents are found by structured keys first (vendor, exception class,
      contract version) and ranked by embedding second. The planner receives
      typed references, never example text. At recall the clause a precedent
      cites is checked again against the registry.
   e. Supersession is deterministic: a vendor fact is keyed by vendor and
      attribute; a newer confirmed row supersedes an older confirmed row and
      keeps it with a pointer and a time; a claim never supersedes a fact.
   f. No deliverable gives the durability of pending approvals as a reason for
      the memory feature. It belongs to the human-in-the-loop feature; the
      memory claim rests on the memory tables.
5. A2A, while it stays in the claim list (plan Section 4.5).
   a. Contacting a vendor is a typed plan step executed by a graph node. Code
      chooses the vendor from the invoice's vendor identifier against an
      allowlist. No tool offered to a model sends messages, and no prompt lists
      the remote agents.
   b. The desk answers input-required by code from ledger facts through a
      template. A question the ledger cannot answer becomes a postcondition
      failure, then a revision or a hold; never a model-written reply and never
      an escalation to the clerk.
   c. Before the first send, the desk writes the message identifier and the
      context identifier it chooses in the transaction that records the
      intent to send; it writes the task identifier the server assigns when
      the reply arrives. After a restart or a new revision it recovers an open
      task by `GetTask` on the stored task identifier and sends nothing again.
      If the restart fell between the send and the stored reply, the desk
      sends the same message with the same message identifier, and
      counterparty, which stores message identifiers, returns the existing
      task instead of opening a second one. The scheduler tick advances open
      vendor tasks by the stored identifiers.
   d. The migration role creates the task-store table; the store is built with
      table creation turned off, and the vendor role holds no schema right.
      Each vendor token is bound to the user of the server's call context, so
      that one vendor cannot read or cancel another vendor's task.
   e. A stubborn vendor's next round after a terminal state is a new task in
      the same context that refers to the earlier task.
   f. The raw frame panel is built from the project's own capture (a client
      transport and server middleware), linked to the case trace.
   g. Each persona's input-required condition is a rule in counterparty code
      (for example a request without a delivery-note reference), so that the
      round trip is reproducible in evaluation and in the video; the
      persona's model writes the content of its answers.
6. Names and starting points (plan Section 5). No service starts from a
   sample's starter code, the protocol test kit's generated server or a
   framework's default wrapper, and the source does not reuse the identifier
   sets that mark the public samples; the list is in the plan. Names are not
   structure, but a grader matches on them first.
7. Evaluation and deliverables (plan Sections 7 and 10).
   a. The rules-only baseline is the shape the public accounts-payable samples
      build (deterministic match, tolerances, a threshold route, registry
      lookups); the report and the slides say so. A-5 is judged on the five
      classes that need contract language: volume tier, superseding
      amendment, early-payment discount, unit-of-measure mismatch, freight or
      tax not billable.
   b. The slides carry a prior-art table: for each claimed feature the nearest
      public sample and the structural difference. It cites plan-and-execute
      and AdaPlanner, the framework's interrupt documentation and a public
      accounts-payable approval tutorial, the agentic RAG tutorial, the
      framework's memory documentation, the A2A purchasing concierge, the
      transactional outbox pattern, digest-bound approval in public samples,
      and the dual-model pattern behind the reader with no tools. The claim
      rests on the enforcement, not on the idea.
   c. A "Relation to Assignment 3" table in the slides and the README states
      what carried over as lessons and what is new; item 8 gives its core.
   d. The topology slide is drawn as boundaries and grants. Each map row of a
      feature points at the code that differs from the samples; for approvals
      that is the gate transaction, the grants file and the outbox relay, and
      the interrupt line is a supporting row.
   e. The video opens on the boundaries with a live refusal of a payment insert
      by the role of desk, and each feature beat pairs its familiar moment with
      the moment no sample has.
   f. The screens of plan Section 11.2 gain what the storyboard needs: a case
      page with the evidence trail; status pages with the build identifier,
      revision, process start time and image digest prefix; a boundary probe
      that runs an insert into payments as the role of desk inside a
      transaction that is always rolled back and shows the refusal; a view that
      compares the plans of two cases; the model-call count of each step in
      the trace and in the frame panel; an event when the closed-type
      allowlist excludes a field; red-team rows for clerk uploads with their
      canary counts; the writer role and recall events in the memory view;
      goods receipts with delivery-note numbers and demo cases generated from
      seed constraints. The probe sits behind sign-in and also runs as a
      scheduled self-check and in the evaluation, so it is not a demo-only
      path. The video's time target is measured on the realistic timing of
      rehearsals, not on the narration formula; model waits are cut on camera
      and each cut is labelled with its measured length.
   g. The rehearsal gate of M10 counts full storyboard runs (case 1 from
      upload to its final state, the other cases to their approval requests):
      19 of 20 headless runs. A full run passes only if every beat in it
      passes, so this is stricter than rule 3 of ADR 0004 (each beat 19 of
      20) and tightens it for a recording made in one take. The summary line
      in `milestones.json`, which changes only with the owner's approval, is
      implied by it and stays as it is.
   h. In every evaluation run the controller is a script that decides from
      the approval packet alone by a fixed rule (approve unless the packet
      shows a tamper flag, a bank-detail change the ledger does not confirm,
      or an amount above the recomputed ceiling) and never reads gold labels.
      The ablation of approvals is the test-only auto-approve wiring, reported
      as the payments the approval step stopped; the ablation of A2A disables
      vendor contact on the classes that need vendor records.
8. What differs from Assignment 3 (ADR 0002, item 5), on the recorded facts
   of `m0-assignment3-design-facts-20261119.json` (facts E3-01 to E3-79, read
   from Assignment 3's own files by a review agent).
   a. Approval. Assignment 3 already kept the effect away from the model: the
      owner approved a mail by a typed command in a private chat, the approval
      was bound to a hash of the mail and checked by a separate broker process
      that runs no model, and it lived only in that process's memory and was
      lost on a restart (E3-01 to E3-06); one accepted residual risk let a
      process holding the broker key send without the owner (E3-10). This
      design carries that lesson and changes its form: the decision is a
      durable relational row; the decision, the payment and the outbox row
      commit in one database transaction; the boundary is a separately
      deployed service enforced by database grants with a removal test; the
      approver is a signed-in controller who cannot be the requester; the gate
      recomputes the payable ceiling from the ledger; four outcomes exist; and
      a pending approval survives a restart and a redeploy. The slides and the
      README present the gate as that lesson, generalized, not as a new idea.
   b. Memory. In Assignment 3 the model wrote free-text memory entries with a
      tool, a code gate blocked that tool in a turn that had read external
      text, and the entries were read back into the system prompt (E3-14,
      E3-18, E3-23, E3-25). Here the model writes no trusted memory at all:
      trusted rows are typed relational records written only by gate from a
      controller's decision or a ledger event, each tied to its source, and a
      vendor's claim stays in a separate table.
   c. Complexity floor (OBJ-07). The measures compared are those the two
      assignments share: deployed services with their own identity (Assignment
      3: one Cloud Run instance with seven processes in one container), agents
      with their own model loop (Assignment 3: one), guardrail layers with a
      test that fails when the guard is removed (Assignment 3: three), and
      tasks in the evaluation result of record (Assignment 3: 26 grader tasks
      and a sealed suite of 97). The count of claimed features is not compared:
      the two handouts' menus differ, and Assignment 3 claimed six features
      from its own menu.
   Why: in this application the risk is money moved on the word of a model or
   a counterparty, so authority sits outside the process that reads untrusted
   text, and it must survive a restart.
9. The test plan carries a check for each item that can be checked; the rows
   cite this record in their plan reference.

Refinements found by the review of the test plan (the record is
`planning/evidence/m0-test-plan-review-20261119.json`):

10. Deployed passwords (refines ADR 0014). The fixture accounts committed for
    local runs have passwords that the deployed services refuse. Deployed
    clerk and controller passwords are set by the owner and held as secrets.
11. Checks across features. A feature milestone that needs another feature's
    machinery (a replan from an approval, a dispute step from the planner, a
    durable vendor wait for the planner) runs its check against the shared
    types and the named stub nodes that the M3 skeleton fixes, with labelled
    test doubles, and M9 runs those checks again on the merged build. The
    milestone order stays as adopted; it changes only with the owner's
    approval.
12. The inventory of AI tools and models is kept in the ledger from M0: a tool
    or model is recorded in the work unit in which it is first used.
13. The result of record gains 30 sealed two-session sequences, drafted with
    the test-set specification in M2, sealed with the test set in M9, and run
    in the three passes and with the memory ablation. Without them the result
    of record shows nothing about cross-session memory, and its count of
    distinct tasks (120) stays below Assignment 3's 123 on the measure of item
    8c; with them it is 150. Cost: 180 more sessions in the three passes, plus
    the memory ablation on the sequences; the A-7 projection includes them,
    and the owner's spend cap applies.

## Alternatives

- Record the neighbours and leave the plan as adopted. The comparisons at the
  exits of M4 to M8 would then find a slide toward the tutorial shape only
  after the code exists, and the defect in step 1 of the seam would surface in
  spike A-2 at the earliest.
- Change the application or drop a feature. Not needed: no public sample read
  has the whole shape, and each feature has a structural distance that can be
  built and tested.
- Memory, lighter variant: desk inserts trusted rows that must reference a
  decision. Rejected for the variant above, in which the database grants
  enforce the rule; it costs one more insert in a transaction that already
  exists.

## Consequences

- Grading risk: lowers the tutorial-follow risk under Originality and Design
  and the works-once risk under Technical Implementation, and makes each
  claimed mechanism visible in the trace, the map and the video. What remains:
  at the level of its loop each feature is still the standard pattern, and the
  handout prescribes part of it. The deliverables say so plainly and place the
  claim on the mechanisms above; a claim that a grader can refute from a public
  tutorial would cost more than the admission.
- Technical risk: more work inside M4 to M8 (a predicate catalogue, the
  write-before-send rule, the memory grants and the packet delta, the
  task-store setup). The feature budgets of plan Section 11.4 are expected to
  absorb it; that is an agent estimate. The correction of step 1 of the seam
  removes a defect that spike A-2 would have met. The memory change makes M8
  depend on the gate transaction of M6, which the milestone order already has.
  The sealed two-session sequences of item 13 raise the model spend of the
  sealed evaluation; if the A-7 projection does not fit the cap, the owner
  decides between a higher cap and the cut order of ADR 0004, as A-7 already
  says.
