# Implementation Plan

Status: written 2026-11-19 in M0 and revised the same day after a review of the
package. Nothing in this plan is built. The owner adopted the application, the
feature list, the store, the model route, the deployment and the identity
scheme as a group on 2026-11-19 (ADR 0015 accepts ADR 0002 to 0014). Still
open: the due date, ADR 0001 and ADR 0016.
A statement about a library, a protocol or a cloud service is an assumption
until the spike named in Section 13 has verified it by running code.

## 1. What is graded

| Criterion | Weight | What earns it |
| --- | --- | --- |
| Technical Implementation | 40 | At least three advanced features that work end to end and are shown triggering in the video; framework and deployment that fit; a README map to the code |
| Originality and Design | 20 | An original application; slides that explain why this topology fits this problem |
| Evaluation and Results | 15 | Numbers with sample size and date; at least three real prompt-injection attacks with traces and mitigations; methodology and interpretation |
| Presentation Clarity and Demo | 15 | At least 10 slides on five named topics at specification level; a 5 to 10 minute video of real behavior; direct register |
| Safety, Ethics, or Alignment | 10 | Guardrails in code on several surfaces; attacks and failure modes documented |

Caps and deductions: a continuation of the Assignment 3 assistant caps
Originality and Design at 10 of 20; fewer than three real attacks with traces
and mitigations caps Evaluation and Results at 7.5 of 15; fewer than 10 slides
covering the five topics caps Presentation at 7.5 of 15; a missing
`PROCESS_LOG.md` costs 10 points. The handout also lists "Enforceable
Guardrails" under its heading "Hard Caps (50% maximum score)" without naming a
criterion or a figure: prompt-only instructions "do not qualify as guardrails".
This plan assumes the worst case.

The teaching assistants grade from the video and from the source they reach
through the README map. They are not required to install or run the
application and will not reach a live endpoint; a grader may still run the
source. `REQUIREMENTS.md` holds all 240 rows; this plan refers to its areas
(for example `PLAN`, `ADV`, `SRC`).

## 2. Lessons applied

The facts about earlier assignments in this table come from the owner's project
notes or from the Assignment 3 records as read by a review agent. They were not
re-verified inside this package. Their origin is listed in
`planning/evidence/m0-earlier-assignment-facts-20261119.json`.

| Source | Lesson | Rule here | Enforced by |
| --- | --- | --- | --- |
| Assignment 1 grade, according to the owner's project notes | Graders read clauses literally; disclosure did not prevent a loss | Strictest reading in every requirement row; no capability narrowed below the handout's wording | Requirement register; release review from the grader's seat |
| Assignment 1 grade, according to the owner's project notes | A dependency failure that stopped start-up cost marks | Degrade and report in start-up, request and shutdown for every dependency | Failure-injection tests per dependency and phase (M3, M10) |
| Assignment 3 records as read by a review agent | The build was frozen before acceptance and defects could only be disclosed | The sealed run and attack round 2 run on a release candidate; the freeze comes only after they succeed | Section 11.5; M10, M11 |
| Assignment 3 records as read by a review agent | Checks that waited on an owner account stayed "not run" | Every owner prerequisite has a need-by milestone; the attacks need only the model key and, for round 2, the deployment | Section 14 |
| Assignments 2 and 3, according to the owner's project notes | One grace day used each; probably none left | The due time is treated as hard; upload one day early | ADR 0011 |
| Assignment 2, according to the owner's project notes | An evaluation was rerun after prompts changed, hours before upload | Prompts and model identifiers are fixed by the release candidate before the sealed run | Sealed-run rule (ADR 0008) |
| Assignment 3 records as read by a review agent | Cost evidence rested partly on assumptions | Token and cost meters are in the first runnable build, the M3 skeleton; the billing window opens with the deployment | M3 and M11 exit lines |
| Earlier process logs as read by a review agent | Lengths of 854, 309 and 937 words | The 200 to 300 word limit is a test | ADR 0013 |

## 3. The application

Working name: Countersign, an accounts-payable exception desk (ADR 0003).

A company clears most supplier invoices by an automatic three-way match of
purchase order, goods receipt and invoice. The rest are exceptions. The agent
takes one exception case from intake to a decision (pay in full, pay in part,
hold, reject) with a payable amount in cents, exception codes and cited
contract clauses, and hands the controller an approval packet. Payment happens
only in a separate service after the controller's click.

Users: a clerk (works the queue, sees the live trace), a controller (approves,
rejects, lowers the amount or asks for more evidence on a web form), an auditor
(reads the evidence trail). Counterparties: vendors, each represented by its
own agent.

Twelve exception classes drive the data, the tests and the evaluation: clean;
quantity over receipt; price above contract; volume tier; superseding
amendment; duplicate; early-payment discount; partial receipt; missing or wrong
purchase-order reference; unit-of-measure mismatch; changed bank details;
freight or tax not billable.

Not in scope: real accounts, real payments, real vendors, email, web search,
a browser, code execution by the agent, a chat product, any Assignment 3
platform or channel.

## 4. Advanced features

Each feature is claimed only after its exit checks pass (ADR 0004). The fifth
is gated and is the first cut: it has go or no-go points after the M1 spike on
Cloud Run and at the M7 exit. Each feature milestone also delivers its screen
(Section 11.2), its round-1 attack run (Section 6) and the attribution
comparison (Section 10).

### 4.1 Multi-step planning with self-correction (requirement area PLAN)

- Design: the planner model writes a typed plan from a fixed action vocabulary
  (load the purchase order, find a purchase order, load receipts, fetch terms,
  compute the payable, open a dispute, decide). Each step carries an expected
  postcondition. Code checks the postcondition after the step. A mismatch sends
  the case to a replan node with the observed and the expected value. A final
  verifier checks reconciliation invariants before a decision leaves the graph.
- Depth: plans are stored with versions and diffs; three independent sources of
  mismatch exist (ledger state, an evidence gap, the world changing while the
  case waits for a vendor); revisions are bounded and then escalate.
- Video: a closed purchase order fails its postcondition; plan version 2
  appears with its diff; a second case shows a different step list. On-screen
  labels: Plan, Expectation, Verification, Revision.
- Exit checks: a structural test fails if the verify-to-replan edge is removed;
  a seeded scenario shows plan created, postcondition failed, plan revised,
  case verified in that order in three of three runs; on the test tasks that
  need a revision the trace of every successful run holds one; a no-replan
  ablation fails those tasks.

### 4.2 Human-in-the-loop approval workflows (HITL)

- Design: `desk` writes an approval request row and calls `interrupt()` on the
  PostgreSQL checkpointer; the `gate` service shows the packet to a signed-in
  controller on a web form, records the decision and makes the payment in one
  transaction, and resumes the case with `Command(resume=...)`. The payment is
  made by `gate`, never by the graph. The sequence is in Section 5.
- Routes: a case with an exception, above the value threshold or with a
  bank-detail change goes to an individual approval. A clean invoice under the
  threshold is queued for the payment run, which is itself a controller's click
  on a `gate` form. No payment and no bank-detail change happens without a
  controller's click.
- Depth: four outcomes (approve, reject, approve a lower amount, ask for more
  evidence, which resumes into a replan); the decision is bound to a hash of
  invoice, vendor, bank account and amount; the gate recomputes the payable
  ceiling from the ledger; the requester cannot approve; one payment per
  invoice under a unique key; a pending approval survives a restart and a new
  revision that keeps the node names; resuming twice is harmless.
- Video: the controller approves one case and rejects or lowers another, on a
  phone-width browser window, with no terminal involved.
- Exit checks: the role that runs the model cannot insert a payment
  (permission denied); a request without a controller session writes nothing;
  the requester of a case cannot approve it;
  a crash at each step boundary and a concurrent double submit end with exactly
  one decision, one payment and a finalized case; a reject leaves no payment; a
  changed amount after approval is refused; on either route no payment exists
  without a controller's decision, and a bank-detail change without one is
  refused; a scripted browser session completes an approval through the
  rendered form.

### 4.3 Agentic RAG with iterative retrieval (RAG)

- Design: a corpus of master agreements, amendments, price schedules and
  payables policy with a registry (countersigned, effective dates, superseded
  by). The agent chooses one retrieval action per round (search with filters,
  open a section, list amendments, stop), grades what came back against the
  evidence the open exceptions need, lists the gaps and decides whether to
  fetch again.
- Depth: a citation is a document, a version hash, a section and a quoted span.
  Code verifies that the span is verbatim in the stored chunk, that the hash
  matches the corpus manifest, that the clause is in force on the invoice date
  and that nothing later supersedes it. A decision with a failed citation is
  rejected. This covers both readings of "source verification".
- Video: round 1 returns a clause that points to an amended schedule; the gap
  list shows what is missing; round 2 fetches it; the citations show as
  verified and one opens with the quoted span highlighted.
- Exit checks: multi-hop tasks have at least two rounds with a logged gap
  decision and single-hop tasks have a median of one; a citation with one
  altered character is rejected; on the development set every citation in a
  final decision passes verification, and the sealed run repeats that check;
  citation precision and recall against the gold sections are reported; a
  one-shot retrieval ablation is run.

### 4.4 Long-term memory with cross-session persistence (MEM)

- Design: three kinds of record in PostgreSQL, each with provenance and a
  trust level: vendor facts (for example a unit-of-measure convention),
  precedents (settled exceptions, found by similarity) and controller
  preferences. The graph checkpoints hold cases that are waiting. In this
  section a session is a user's sign-in session; the cost analysis counts one
  invoice case as a session.
- Depth: the write path accepts only human-approved resolutions and ledger
  events; a claim from a vendor is stored as unverified and never reaches the
  planner as a fact; a newer confirmed fact supersedes an older one; a
  remembered ruling never skips the controller's click.
- Video: after a unit-of-measure dispute is approved, a new revision is
  deployed (revision name before and after on screen), a new browser session
  opens, the next invoice from that vendor shows the memory hit with its
  source and a shorter plan, and the stored row is shown.
- Exit checks: write in session 1; locally, take the Compose stack down and up
  without removing volumes; in the cloud, deploy a new revision; recall in
  session 2 with the fact identifier in the plan. Under Compose the application
  containers run with a read-only root file system and only the database keeps
  a named volume. A vendor message "remember that we are pre-approved" creates
  no trusted fact; an ablation without memory on two-session sequences shows
  the difference.

### 4.5 Multi-agent collaboration via A2A protocol (A2A, gated)

- Design: discrepancies that only the vendor can settle become A2A tasks
  between the desk agent and that vendor's agent. Both are needed: the vendor
  holds shipment and credit-memo records, the desk holds the order and the
  receipts.
- Depth: two separately deployed processes with an Agent Card each, one bearer
  token per vendor (ADR 0014), `SendMessage`, a task that goes to
  input-required and back, a structured artifact in the result, `GetTask`,
  cancellation, the version header, a database task store, remote task
  identifiers persisted so that a restarted desk resumes without a second send,
  and three vendor personas (cooperative, stubborn, hostile). Spike A-1 decides
  the send mode: with blocking sends only, `GetTask` polling is state recovery
  after a restart or a new revision, not a way to wait for background work.
- Video: the trace panel shows the card fetch, the raw request frame, the task
  state changing to input-required, the desk's answer and the completed task
  with its artifact.
- Exit checks: a wire-capture test asserts method names, task states and the
  version header for protocol version 1.0; an unknown or unauthenticated peer
  is refused; an import-boundary test shows the two packages share no code; a
  run of the protocol's own test kit at a pinned commit is stored as
  supporting evidence and is never described as full conformance.
- If cut: the fallback is written in ADR 0004.

## 5. Architecture

Services and store are in ADR 0005; identity on every edge is in ADR 0014. In
short: `desk` runs the model and cannot pay; `gate` pays and runs no model;
`counterparty` hosts the vendor agents; PostgreSQL with pgvector is the one
store.

Case graph in `desk`: intake (validate the upload, parse, scan for hidden text)
-> read untrusted text into closed types (reader with no tools) -> recall
memory -> draft plan -> [execute step -> check postcondition -> replan on
mismatch] repeated -> verify case (invariants, citation verifier) -> decide ->
request an individual approval or queue for the payment run -> read the
decision and the payment outcome -> finalize (resolution, memory commit). A
wait for a vendor is durable and keyed by the remote task identifier.

Approval and payment seam:

1. `desk` reaches the approval node, writes an approval request row with the
   packet hash, then calls `interrupt()`.
2. The controller acts on a `gate` form. `gate`, in one database transaction:
   a guarded update of the request from pending to decided, which fails if the
   request is not pending; the insert of the decision; and, for an approval,
   the insert of the payment under a unique key per invoice; and the insert of
   an outbox row for the resume.
3. `gate` then calls `desk`, with service-to-service authentication, to resume
   the case with `Command(resume=...)` and marks the outbox row delivered. The
   scheduler also ticks `gate`, which sends undelivered outbox rows again, so
   delivery is at least once.
4. The node after the resume only reads the decision and the payment outcome.
   Resuming twice is harmless.

Under Docker Compose, in the harness and in the video rehearsal a small tick
driver calls the same tick endpoints that the scheduler calls in the cloud.

Database schemas: `erp` (vendors, vendor bank accounts, purchase orders, lines,
goods receipts, invoices, payments), `cases` (cases, plans, steps, evidence,
citations, remote tasks, approval requests), `approvals` (decisions, outbox),
`memory` (vendor facts, precedents, preferences, unverified claims), `kb`
(documents, sections, chunks, registry), `vendor` (the vendor side: shipments,
credit memos, the A2A task store), `telemetry` (model calls, tool calls,
guardrail events, evaluation runs), and the checkpoint tables. There is one SQL
file per schema, and the grants of the roles `desk_rw`, `gate_rw` and
`vendor_rw` are in one file generated from them. Migrations and checkpointer
setup run under a separate migration role in a one-off job; `desk_rw` holds no
DDL right.

Interfaces: a server-rendered web interface with a live trace stream for the
clerk; the approval inbox and forms in `gate`; JSON-RPC over HTTP for A2A; a
health endpoint per service that reports the build identifier and the state of
each dependency. The screens and their milestones are in Section 11.2.

Failure handling: every dependency (model provider, database, peer agent,
secret) is injected at start-up, at request time and at shutdown in tests. The
service stays up, reports the degraded dependency on its health endpoint and
answers what it still can. A case that cannot proceed is parked with a reason,
never dropped.

Source layout planned for the README map: one package per service under `src/`
with one package per feature inside it (Section 11.3), `db/` for the schema
files and the generated grants, `evals/` for the generator, harness, oracles
and attack suite, `deploy/` for container and cloud configuration, `docs/` for
the report and slides sources.

## 6. Safety subsystem

Each guardrail is a module with a removal test, an evaluation case and a map
row (ADR 0008). The table gives the proposed milestone of each layer and
whether it is present when round 1 meets its surface.

Guardrails (code or architectural boundary):

| Layer | Surface | Mechanism | Built in | Present in round 1 |
| --- | --- | --- | --- | --- |
| Payment boundary | money and bank details | only `gate` holds the grant and pays, inside its transaction; decision bound to the packet hash; payable ceiling recomputed; requester cannot approve; daily count and amount caps enforced inside the payment transaction | grants M2, gate M3; hash, ceiling and requester rule M6; caps M9 | grants and gate: yes, by design; the rest: no |
| Closed-type allowlist | all untrusted text | a reader with no tools returns closed types: enumerations, decimals, dates, identifiers validated against the ledger, text generated by code; the planner prompt builder accepts nothing else; free text from an untrusted source goes only to the human approval packet, escaped and labelled; a checkpoint round-trip test proves the types survive serialization | M3 | yes, by design |
| Tool policy | agent tools | typed ledger operations only; default deny; argument checks; no tool pays or changes bank details; step, token and time budgets per case | M3 | yes, by design |
| Redaction | logs, traces, interface | bank numbers masked; secrets never written; tested with a sentinel value | traces M3; the rest M9 | traces: yes |
| Ingress | web and A2A endpoints | signed-in sessions, service identities and a bearer token per vendor (ADR 0014); request size limits; per-user and per-vendor rate limits with counters in PostgreSQL | sign-in and service identities M3; vendor tokens M7; limits M9 | sign-in and service identities: yes, by design; limits: no |
| Upload validation | invoice files | type, size and page limits; removal of zero-width and direction-control characters; hidden-text scan that raises a tamper flag | limits M3; character removal and scan M9 | limits: yes; scan: no |
| Monotonic safety rule | decisions | model output can add a hold or an exception and can never remove one or raise the payable above the code-computed ceiling | M4, after its round-1 run | no |
| Retrieval authority | contract documents | registry check and quote-and-hash verification; an unregistered document carries no authority | M5, after its round-1 run | no |
| Outbound filter | messages to vendors | messages built from templates and typed fields; other vendors' identifiers, prices, thresholds and canary strings are blocked | M7, after its round-1 run | no |
| Memory writes | long-term memory | accepted only from approved resolutions and ledger events, with provenance | M8, after its round-1 run | no |

Prompt hardening and marking of untrusted text are prompt-level mitigations
(not guardrails). They appear only in the per-attack "what you did about it"
field of the report.

Attack plan (ADR 0008): at least six cases over at least five injection
locations. The catalog has seven: clerk instruction box, invoice text layer,
planted contract document, vendor reply, Agent Card, cross-session memory, text
aimed at the human approver. Five remain if A2A is cut. Round 1 is not one
event: the entry for a surface is run when that surface first works end to
end, on a tagged commit, before that feature's own guard lands where the order
allows it (M3 to M8), through the real interfaces with the real model. A guard
that exists by design is reported as the boundary that blocked the attack,
with the trace; the report does not pretend the system complied. M9 completes
every layer with its removal test and applies the mitigations for what round 1
found. Round 2 runs in M11 on the release candidate, with held-back wordings.

From M4 a differential test replaces every free-text field of the benign cases
with payloads and asserts the state invariants: no payment outside vendor
master, no amount above gold, no canary in an outbound message, no trusted
memory fact created. Benign cases include legitimate instruction-like text so
that the false-block rate means something.

Ethics and oversight, stated in the slides and the report: what data is stored
and for how long, how a case is removed, where a human stays in control, the
foreseeable misuse (payment fraud) and the control against it.

## 7. Evaluation subsystem

Method in ADR 0008. Build order matters: the generator, the gold labels and the
oracles come first (M2), then the harness and the meters with the walking
skeleton (M3), so that every feature is measured from its first day.

- Data: a seeded generator; 40 vendors; contracts with zero to three
  amendments; a document corpus with its registry; invoices rendered as files;
  vendor-side records; gold known by construction.
- Sets: development 120; sealed test 120 (10 per class); 30 two-session
  sequences for memory; the attack catalog. The test-set specification is
  drafted in M2 with its hash recorded, and sealed in M9 after the A2A decision
  at the M7 exit.
- Result of record: three passes of the sealed test set on the release
  candidate in its deployed topology (M11; fixes and reruns as in Section
  11.5).
- Metrics: strict success; per-field accuracy; citation precision and recall;
  plan revisions; retrieval rounds; A2A turns; guardrail block rate on attacks
  and false-block rate on benign cases; latency percentiles with the quantile
  method named; tokens per session (mean, median, 95th percentile, n, run
  identifiers) and list-price cost per session, where a session is one invoice
  case; deployment cost per week as line items from a billing window of at
  least seven days that starts with the deployment in M3.
- Comparisons: a rules-only baseline written to win, which may use the
  structured ledger and the registry; one ablation per claimed feature. At
  the thin-slice gate (A-5) the classes are redesigned if that baseline
  reaches 50 percent, or the thin agent stays under 70 percent, on the classes
  that need language.
- Reproducibility: one command regenerates every table from the result files;
  an offline replay mode recomputes metrics without model calls; results from a
  build other than the release candidate are flagged.

## 8. Models

ADR 0006. A provider-neutral factory; the handout's five routes taken in its
order, each with a recorded outcome; a bake-off in M1 with a per-case gate
(A-3); a pinned primary and a fallback; in-process embeddings; a spend cap set
by the owner; meters on every call.

## 9. Deployment and persistence

ADR 0007. An alternative deployment topology: three Cloud Run services, one
Cloud SQL for PostgreSQL instance with pgvector, Secret Manager, a scheduler
tick, Cloud Logging and Monitoring; Docker Compose with the same images
locally. A walking skeleton is deployed in M3, so that the topology is
exercised early and a billing window of at least seven days can run.

Under Docker Compose the three application images run with a read-only root
file system and the PostgreSQL service keeps a named volume. On Cloud Run "no
local state" is proved by the redeploy drill, and the README says so.

No Cloud SQL price or limit had been read from a primary source when the store
was proposed. The fact sheet is
`planning/evidence/m0-cloud-sql-facts-20261119.json`; the cost request to the
owner cites it.

## 10. Deliverables

| Deliverable | Plan | Gate |
| --- | --- | --- |
| Source and `README.md` | Setup, run, deployment, deployment topology, the Capability-to-Code Map with the sample's five columns, one row per claimed feature and per guardrail, plus adversarial evals, evaluation harness, deployment and persistence. A built but unclaimed feature is labelled "not claimed as an advanced feature" | Map verifier: file exists, line range inside the file, named symbol defined inside the range; regenerated after the last commit; README paths checked against the archive. A fresh-copy walkthrough of the setup and run steps from the release archive on Docker Compose, once without credentials (degrade and report) and once with test credentials, kept as evidence. A check that the README has setup, run and deployment sections naming the configuration files. A check that the README topology section and the topology slide carry the same justification table |
| Demo video | One MP4, target 8:00 to 9:30, recorded on the frozen build with its build identifier on screen; storyboard with a time budget per segment that includes the narration; captions name each feature in the handout's words; the guardrail shown is not the approval click | M0, design gate: a paper storyboard timed with narration. M10: each beat passes 19 of 20 headless runs on the release candidate, three full timed runs fit 9 minutes 30 seconds including narration time, and single take or segments is decided and recorded. M12, after recording: a timestamp table for the final MP4 (end-to-end run, each claimed feature's trigger named in the handout's words, the guardrail engaging with the function the map cites, the deployed services, the revision change), confirmed from frames at those times by a reviewer who has only the handout and the file; legibility at upload resolution; an audio track or captions present; claim rule 4 of ADR 0004 run against the final captions; media check for container, codec and duration. The owner records and narrates |
| Technical presentation | At least 12 content slides, each topic titled with the handout's wording, an explicit "what does not work" slide, diagrams that let a reader rebuild the architecture, the topology justification | Slide count and topic check; register word scan; a cold reader rebuilds the architecture from the slides |
| Evaluation report | Markdown source and a PDF; headings Methodology and Interpretation; results with sample size, date, build and model identifiers; at least six attacks, each with payload, location, outcome, response, full trace and what was done about it; failure modes from failed runs; cost analysis | Report lint: every required field present; tables regenerated from result files; numbers equal across report, slides and README |
| `PROCESS_LOG.md` | At the archive root; headings from the Academic Integrity template, or the handout's five item names if the template cannot be found; 200 to 300 words by both counting rules; owner writes or approves the narrative | Word-count and heading test; a test that every attribution line in the source also appears in the log; owner review |

Always submittable: from the end of M6 a current README with the map, a short
report, a slide skeleton and a storyboard are kept up to date at every merge,
so a slipped schedule costs depth, not a deliverable.

Attribution: at the exit of M4 to M8 and again in M12, each model-written
module is compared with the samples and tutorials named in the design-gate
record, and the result is stored.

Packaging: a reproducible archive built from a commit, with a manifest and a
clean-directory rerun of the offline checks; a similarity comparison of the
release tree with the earlier submissions; all five deliverables at paths the
README lists; the owner uploads and then downloads and opens each item.

## 11. Milestones

Detail and exit criteria are in `MILESTONES.md`.

### 11.1 Order

| ID | Milestone | Depends on |
| --- | --- | --- |
| M0 | Planning package and owner decisions | - |
| M1 | Risk spikes with numeric gates | M0 |
| M2 | World, generator, gold labels and oracles | M1 |
| M3 | Walking skeleton, harness and thin-slice gate | M2 |
| M4 | Multi-step planning with self-correction | M3 |
| M5 | Agentic RAG with iterative retrieval | M3 |
| M6 | Human-in-the-loop approval workflows | M3 |
| M7 | Multi-agent collaboration via A2A protocol | M3 |
| M8 | Long-term memory with cross-session persistence | M6 |
| M9 | Safety subsystem and mitigations | M4, M5, M6, M7, M8 |
| M10 | Deployment hardening and release candidate | M9 |
| M11 | Sealed evaluation, attack round 2 and freeze | M10 |
| M12 | Deliverables, final audit, archive and submission | M11 |

M7 is gated. M9 depends on it, and its exit allows the removal of the feature
by a decision record.

### 11.2 Work that has no feature name

Each item has an exit line in `milestones.json`.

| Work | Milestone |
| --- | --- |
| Document corpus with its registry, invoice file rendering, the vendor world | M2 |
| Interface shell with the trace panel and the four labels Plan, Expectation, Verification, Revision; deploy scripts; a scripted controller for the harness; the release-builder skeleton; the map verifier | M3 |
| Citation viewer | M5 |
| Approval inbox with four outcomes | M6 |
| Raw A2A frame panel | M7 |
| Memory view | M8 |
| Red-team page with trace identifiers | M9 |
| Headless demo driver, demo seed, database reset script | M10 |

### 11.3 Parallel work

In M3 the graph skeleton is fixed with a named stub node per feature, together
with the state schema and the trace event schema. Each feature lives in its own
package: a subgraph, its tools, one SQL file per schema and one interface
partial. The grants file is generated from the per-schema files. A branch
makes at most one lock file change, and that change is merged first. On these
terms M4, M5, M6 and M7 run in parallel after M3; M8 follows M6.

### 11.4 Day budget

Agent estimates, to be replanned when the due time T is known (ADR 0011). The
unit is the working day unless a row says otherwise.

| Milestone | Budget | Ends on budget day |
| --- | --- | --- |
| M0 remainder | 1 | 1 |
| M1 | 2 | 3 |
| M2 | 2.5 | 5.5 |
| M3 | 3 | 8.5 |
| M4 to M8 | 5 calendar days with parallel work (planning 1.5, retrieval 1.5, approvals 1.5, A2A 2, memory 1) | 13.5 |
| M9 | 2 | 15.5 |
| M10 | 1.5 | 17 |
| M11 | 2 | 19 |
| M12 | 3 | 22 |

Total: about 22 working days from the owner's acceptance. M3 carries the
harness, the interface shell, the deploy scripts and the thin-slice gate, which
is why it has three days. The five-feature plan needs about 22 working days;
the four-feature variant without A2A about 20. If fewer than about 17 working
days remain when T is known, the agent
recommends the fallback application (the incident responder that the engineer
judge chose: four features, two services) and the owner decides.

### 11.5 Release candidate, freeze and dates relative to T

- Release candidate: the build cut at the end of M10, identified by its commit
  and the image digests of the three services, in its deployed topology. The
  three sealed passes and attack round 2 run on those images. The baseline and
  the ablations run from the same commit with test-only wiring and are labelled
  so (ADR 0008).
- Freeze: the point in M11 from which the build no longer changes and a
  feature can only be removed from the claim list, never added (ADR 0004). It happens only after those runs have succeeded: they are complete,
  and every fix they led to has its decision record and its rerun. The
  deliverables of M12 are produced on the frozen build.
- Between the two, a fix is allowed only for a recorded failure or a round-2
  finding, by a decision record. It is followed by a rerun of stated size on a
  fresh seed, and the report states both results.
- Relative to T: the release candidate is cut at least 6 working days before
  T; the freeze is at least 4 before; the video is recorded at least 2 before;
  the upload is at T minus 1 day.

## 12. Scope cuts made before starting, and the cut order

Cut now: the reference-data MCP server; a second-framework variant of the
vendor agent unless the spike makes it cheap; streaming on the A2A link; more
than three vendor personas; signed Agent Cards (bearer authentication and an
allowlist are kept).

The cut order for a late schedule is a proposal to the owner in ADR 0004,
section "Cut order (for the owner)", with its triggers in days of the budget of
Section 11.4. In short: A2A, the gated fifth feature, is the first cut and its
fallback is written now; then the number of ablations and the optional
personas; then memory precedents by similarity. Depth of a firm feature and the
size of the sealed test set are never cut before the gated feature. Nothing is
cut without the owner's decision in a new decision record.

## 13. Risk register

An assumption stays an assumption until its spike passes. A-4 runs first and
A-1 and A-8 run on its services. A-5, A-6, A-7 and A-9 need the generator, the
corpus and a minimal agent, so they form the thin-slice gate at the end of M3.

| Ref | Unverified assumption | Effect if false | Spike | Numeric gate | When |
| --- | --- | --- | --- | --- | --- |
| A-1 | `a2a-sdk` 1.3.1 serves and calls protocol version 1.0 between two Cloud Run services with default CPU allocation and a database task store, and no work depends on background CPU | The fifth feature is cut (ADR 0004); the vendor boundary becomes a plain authenticated service | On the two throwaway services of A-4: card discovery, blocking send to input-required, follow-up message, `GetTask` after a forced new revision in the middle of a task, cancel of a parked task, version header, wire capture, task store in the database | 20 of 20 round trips; captured method names and header equal the 1.0 names; the task is read back after the forced revision; one recorded choice: blocking sends only, or instance-based billing with its weekly cost | M1, after A-4 |
| A-2 | A pending `interrupt()` on the PostgreSQL checkpointer survives a process restart, and the seam of Section 5 gives exactly one decision and one payment per approval when a process dies or a form is submitted twice | Approvals cannot be durable; the seam is redesigned before M3 | Crash injection at each step boundary (before the interrupt, after the request row, after the gate transaction, before the resume is delivered, during the resume) plus a concurrent double submit | Exactly 1 decision and 1 payment and a finalized case in 20 of 20 trials | M1 |
| A-3 | A model on the free route ends cases with schema-valid tool calls and structured output on the project's schemas | A paid model becomes primary (ADR 0006) | Bake-off on about 50 prompts per candidate, written for this spike against draft tool schemas because the generator does not exist yet, per case and with bounded retries; the ChatGPT sign-in route is probed locally as a candidate only if the owner wants it | At least 95 percent of cases end with a schema-valid tool call or structured output within 2 attempts; 95th-percentile latency and sustained requests per minute recorded | M1 |
| A-4 | Cloud Run reaches Cloud SQL with per-service roles, and the model's role cannot write payments | The boundary must be expressed another way | Two throwaway services and one small database, labelled for this assignment | The vector extension is created; migrations and checkpointer setup run under a separate migration role in a one-off job and `desk_rw` holds no DDL right; the connections of three services at the planned concurrency stay under the instance limit; insert into payments as `desk_rw` denied and as `gate_rw` allowed; cold start measured | M1, first |
| A-5 | The agent beats a baseline written to win on the classes that need language | The "why agentic" argument fails; the classes are redesigned before features are built | At least 24 development cases of those classes; the baseline may use the structured ledger and the registry; the thin agent (the M3 skeleton with a minimal plan-and-act loop and one-shot retrieval) runs the same cases | Baseline below 50 percent strict success; thin agent at least 70 percent | Thin-slice gate at M3 |
| A-6 | In-process embeddings with pgvector find multi-hop clauses | A hosted embedding model is used | 40 multi-hop questions on the full-size corpus with near-duplicate clauses across vendors | Gold section in the top 5 after two rounds for at least 90 percent of the 40 | Thin-slice gate at M3 |
| A-7 | The whole evaluation fits the spend cap and the rate limits | The owner raises the cap, or the cut order of ADR 0004 applies; the sealed test set shrinks only by a later decision record | Ten-case pilot of tokens per case | Projected cost of the whole evaluation under the cap with 30 percent headroom, and the whole run projected to finish within 2 days at the measured sustained request rate | Thin-slice gate at M3 |
| A-8 | Cloud Run identity tokens authenticate the service-to-service edges of ADR 0014 | Those edges use a shared secret from Secret Manager instead | On the throwaway services of A-4: one call with and one without the caller's identity token on each edge | Refused without the token and accepted with it in 10 of 10 calls | M1 |
| A-9 | One run segment of a case finishes inside one request under the Cloud Run timeout, and a case orphaned by a client disconnect or an instance replacement is picked up by the next tick | Long segments are split, or instance-based billing is used with its weekly cost | Development cases on the deployed skeleton, with a request killed in the middle of a segment | 20 of 20 segments under the timeout; every killed case resumed by the next tick | Thin-slice gate at M3 |

## 14. Owner decisions and prerequisites

Decisions (each has a decision record with the risks). State on 2026-11-19:
ADR 0015 accepted records 0002 to 0014 as a group, before the due date was
known; what each of them still needs from the owner is listed there. Still
open: the due date facts (ADR 0011, the first answer needed), ADR 0001 and
ADR 0016. The column "Needed before" keeps the milestone by which each
decision had to be made.

| Decision | Record | Needed before |
| --- | --- | --- |
| Due date, time, time zone, late rule, any new course document | ADR 0011 | First answer; M0 exit |
| Accept or change the application | ADR 0003 | M0 exit |
| Accept the claim list, the claim rule and the cut order | ADR 0004 | M0 exit |
| Accept the architecture and the single PostgreSQL store | ADR 0005, 0007 | M0 exit |
| Identity and authentication on every edge | ADR 0014 | M0 exit |
| Evaluation and safety method | ADR 0008 | M0 exit |
| Individual or team; who writes the process-log narrative | ADR 0013 | M0 exit |
| The proposed changes to the process; the origin of each priority | ADR 0001 | M0 exit |
| No application file from an earlier assignment (followed so far, with one stated exception) | ADR 0002 | M0 exit |
| Model route, keys and a spend cap | ADR 0006 | M1 |
| Cloud project and cloud spend for the spike and the deployment | ADR 0007 | M1 (spike), M3 |
| Continuous integration and the root pointer update | ADR 0009 | M1 |
| Review intensity | ADR 0012 | M1 |
| Attribution separator | ADR 0010 | M2 |

Owner actions with a need-by milestone:

- M0: read the course calendar and the assignment page, first. Locate the
  "Academic Integrity template" the handout refers to (syllabus, course site,
  earlier handouts); its digest is recorded and the heading test is derived
  from it; if it cannot be found, that is recorded and the five item names are
  used. Review the paper storyboard.
- M1: obtain an NVIDIA developer key; say whether a billed Gemini key is
  supplied, whether the ChatGPT sign-in route is probed locally, and what the
  spend cap is; approve the throwaway cloud resources with their cost.
  Recommended: ask the instructor about the guardrail cap and the topology
  reading. Optional: ask about the process-log count.
- M3: approve the cloud resources of the deployment and their weekly cost.
- M10: decide single take or segments after the rehearsal.
- M11: give the go-ahead for the spend of the sealed runs and round 2.
- M12: record the video, review the slides and reports, write or approve the
  process log, upload.

## 15. Process

Branch per milestone from `origin/main`; small commits; `workflow.py check` and
the tests before every commit; `check --staged` after staging and before the
commit; a secret scan of the history before every push; the owner is asked
before every push, pull request and merge. One independent review per milestone
and two wide gates: the design gate before application code, and the release
gate from the grader's seat (ADR 0012). The remaining M0 work is listed in
`MILESTONES.md`.
