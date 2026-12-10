# Technical Presentation: Slide Outline

The source of the technical presentation (Deliverable 3). The deck is built
from this outline on the frozen build, and every number on a slide comes from
a recorded result, with its sample size, date and mode; a single run is
labelled as one. Slides whose title starts with one of the handout's five
topics carry that topic; the title, Originality, Deployment topology and
closing slides are not counted among them. The two Originality tables and the
Deployment topology slide are copies of the README sections of the same name.
Figures of the result of record come from the M11 campaign on release
candidate 4 (three passes, 2026-12-08 to 2026-12-09).

## Slide 1: Countersign, an accounts-payable exception desk

- CSCI 599 Agentic AI, Fall 2026, Assignment 4. Individual submission.
- An invoice that does not match its order, receipt or contract is
  investigated by an agent; a controller approves the payment in a second
  service that runs no model.
- Users: a clerk uploads invoices and follows each case's live trace on desk; a controller approves, rejects, lowers the amount or asks for more evidence on gate's form; an auditor reads a case's evidence trail on desk's case page (with a desk sign-in; there is no separate auditor role). Vendors are counterparties, each represented by its own agent.

## Slide 2: Architecture and design decisions: three services and one store

- desk runs the models and cannot pay; gate runs no model and holds the
  approval forms and the only code that inserts payments; counterparty hosts
  one A2A agent per vendor; PostgreSQL with pgvector is the one system of
  record.
- The boundaries are database grants: desk_rw, gate_rw and vendor_rw
  (`db/grants.sql`); desk_rw has no write on payments, decisions or trusted
  memory.
- Models: `claude-haiku-5-5` on the Claude API, `gemini-3.5-flash-lite` on the
  Gemini API as fallback; with neither answering, a case parks as
  dependency_unavailable instead of guessing.
- Why each choice fits accounts payable:
  - Three services: invoice fraud arrives in the text the agent must read, so
    the process that reads it holds no way to move money.
  - One A2A agent per vendor: a vendor is another organization with its own
    agent, so the honest interface is a wire protocol.
  - PostgreSQL with pgvector as the one store: payments need transactions,
    the boundary needs role grants, and the ledger, cases, approvals, memory,
    contract vectors and checkpoints must all outlive every process.
  - Database grants as the boundary: they hold when the model is fully
    hijacked, because the database itself refuses desk_rw's payment insert.
  - The models: an investigation step must end in a schema-valid tool call or
    structured output, which both models gave in every bake-off case on the
    project's schemas; the primary cost least per case, and the faster Gemini
    candidate serves only while the primary's provider is unavailable.
  - Cloud Run services: approvals and disputes wait hours or days, so compute
    is released between events and all state is external.
  - Cloud Scheduler ticks: the work is request-driven, so a scheduled tick
    moves open vendor tasks and resends undelivered resumes without a user.
  - Secret Manager: each credential is readable only by the service account
    that needs it, so the service that reads invoices never holds gate's
    database password.

<div class="arch-page">
<div class="arch-heading"><span class="slide-number">Slide 2 (continued)</span>Architecture and design decisions: three services and one store</div>
<div class="arch">
<div class="arch-main">
<div class="arch-cloud">
<div class="arch-cloud-label">Google Cloud, region us-central1: three Cloud Run services, Cloud SQL, Cloud Scheduler, Secret Manager</div>
<div class="arch-strip">
<div class="arch-box"><b>Cloud Scheduler</b>: jobs csci599-a4-tick-desk and csci599-a4-tick-gate call POST /internal/tick every 5 minutes</div>
<div class="arch-box"><b>Secret Manager</b>: one secret per credential, readable only by the service account that needs it</div>
</div>
<div class="arch-services">
<div class="arch-svc arch-cp">
<div class="arch-svc-name">counterparty</div>
<div class="arch-svc-id">Cloud Run service csci599-a4-counterparty, role vendor_rw</div>
<div class="arch-item">One A2A agent per vendor: an Agent Card and a JSON-RPC endpoint; its own model (its own model_routes.json) words the replies; its tools read only its vendor's shipments and credit memos <span class="tag f">A2A</span></div>
<div class="arch-item">A bearer token per vendor (VendorBinding); body size and per-vendor rate limits (VendorIngress) <span class="tag g">G5</span></div>
<div class="arch-item">The SDK's task store on vendor.a2a_tasks <span class="tag f">A2A</span></div>
</div>
<div class="arch-link">
<div class="arch-hline arch-left"></div><div>desk calls counterparty: A2A protocol 1.0</div>
</div>
<div class="arch-svc arch-desk">
<div class="arch-svc-name">desk</div>
<div class="arch-svc-id">Cloud Run service csci599-a4-desk, role desk_rw; runs the models, cannot pay</div>
<div class="arch-item">Clerk's upload <span class="arr">-></span> intake, before the graph: validating the upload, parsing it and reading its untrusted text into closed types <span class="tag g">G6</span></div>
<div class="arch-graph">
<div class="arch-graph-label">Case graph: LangGraph StateGraph, checkpointed to PostgreSQL (LeasedSaver)</div>
<div class="arch-item"><span class="node">memory_recall</span> <span class="tag f">Memory: recall</span> <span class="arr">-></span> <span class="node">draft</span> <span class="tag f">Planning</span> <span class="tag g">G2</span> <span class="arr">-></span> <span class="node">dispatch</span> <span class="tag f">Planning</span> <span class="tag g">G3</span> <span class="arr">-></span> <span class="node">check</span> <span class="tag f">Planning</span> <span class="arr">-></span> on a recorded mismatch <span class="node">replan</span> <span class="tag f">Planning</span> <span class="tag g">G2</span></div>
<div class="arch-item">dispatch <span class="arr">-></span> <span class="node">retrieval</span> (choose_action, cover_needs, run_action) over contract sections in pgvector <span class="tag f">RAG</span> <span class="tag g">G3</span> <span class="tag g">G8</span></div>
<div class="arch-item">dispatch <span class="arr">-></span> <span class="node">vendor_contact_and_wait</span> <span class="tag f">A2A</span> <span class="tag g">G9</span>; a vendor's statement is kept only as an unverified claim <span class="tag g">G10</span></div>
<div class="arch-item"><span class="node">verify</span> <span class="tag f">Planning</span> <span class="arr">-></span> <span class="node">decide</span> <span class="tag g">G7</span> <span class="tag g">G8</span> <span class="arr">-></span> <span class="node">approval_request</span> <span class="arr">-></span> <span class="node">interrupt</span> <span class="tag f">HITL</span> ... <span class="node">decision_read</span> <span class="tag f">HITL</span> <span class="arr">-></span> <span class="node">finalize</span></div>
</div>
<div class="arch-item">Boundary probe (run_boundary_probe) at every tick and on the status page: the grant refuses desk_rw's insert into payments <span class="tag g">G1</span></div>
<div class="arch-route"><b>Model route</b> (ModelFactory): Claude API claude-haiku-5-5, primary <span class="arr">-></span> Gemini API gemini-3.5-flash-lite, fallback <span class="arr">-></span> neither answers: the case parks as dependency_unavailable</div>
</div>
<div class="arch-link">
<div class="arch-hline arch-right"></div><div>desk inserts the approval request row; gate reads it</div>
<div class="arch-hline arch-left"></div><div>gate calls desk: POST /internal/resume</div>
</div>
<div class="arch-svc arch-gate">
<div class="arch-svc-name">gate</div>
<div class="arch-svc-id">Cloud Run service csci599-a4-gate, role gate_rw; runs no model</div>
<div class="arch-item">Controller's form: approve, reject, a lower amount, more evidence <span class="tag f">HITL</span></div>
<div class="arch-item">Decision transaction (GateStore.decide): guarded update, decision, payment <span class="tag g">G1</span>, trusted memory rows <span class="tag f">Memory: write</span> <span class="tag g">G10</span>, outbox row <span class="tag f">HITL</span></div>
<div class="arch-item">Daily count and amount caps (enforce_daily_caps) <span class="tag g">G1</span></div>
<div class="arch-item">Outbox relay: the resume, sent again by the tick until delivered <span class="tag f">HITL</span></div>
</div>
</div>
<div class="arch-box arch-edges">On every edge of the three services: sessions, identities, vendor tokens, body size and rate limits <span class="tag g">G5</span>. Redaction of traces, logs, pages and health answers: Redactor in desk and gate, counterparty's own redaction module <span class="tag g">G4</span></div>
<div class="arch-box arch-store"><b>Cloud SQL for PostgreSQL with pgvector</b>, instance csci599-a4-sql, database countersign: schemas erp (the ledger and payments), cases (cases, plan versions, approval requests), approvals (decisions, outbox), memory (trusted rows and unverified claims), kb (contract sections and their vectors), checkpoint (the LangGraph checkpointer), vendor (vendor records and the A2A task store), telemetry (traces, model and tool calls); role grants in db/grants.sql <span class="tag g">G1</span> <span class="tag g">G10</span></div>
</div>
<div class="arch-box arch-harness"><b>Evaluation harness</b> (evals/harness, on Compose or the deployed services): run() uploads each task through desk's intake; ScriptedController decides every packet on gate's form by a fixed rule and never reads gold; the oracles (evals/oracles) score each task's snapshot, exported as eval_ro, and alone read gold; the runners write each run as a row of the rows files (evals/harness/campaign_rows.py) that the judges read (scripts/m11_judges.py); result files redacted by a generated copy of Redactor <span class="tag g">G4</span></div>
</div>
<div class="arch-legend">
<div class="arch-legend-title">Claimed features</div>
<div class="arch-legend-item"><span class="tag f">Planning</span> Multi-step planning with self-correction</div>
<div class="arch-legend-item"><span class="tag f">RAG</span> Agentic RAG with iterative retrieval</div>
<div class="arch-legend-item"><span class="tag f">Memory</span> Long-term memory with cross-session persistence</div>
<div class="arch-legend-item"><span class="tag f">HITL</span> Human-in-the-loop approval workflows</div>
<div class="arch-legend-item"><span class="tag f">A2A</span> Multi-agent collaboration via A2A protocol</div>
<div class="arch-legend-title">Guardrail layers (README map) and where each is enforced</div>
<div class="arch-legend-item"><span class="tag g">G1</span> Payment boundary (permission scoping): only gate's role pays, inside its decision transaction <span class="where">db/grants.sql; gate's decision transaction (src/gate/store.py, src/gate/caps.py); desk's boundary probe (src/desk/probe.py)</span></div>
<div class="arch-legend-item"><span class="tag g">G2</span> Closed-type allowlist for untrusted text <span class="where">desk, draft and replan: the planner prompt builder (src/desk/safety/allowlist.py)</span></div>
<div class="arch-legend-item"><span class="tag g">G3</span> Tool policy: typed ledger operations, default deny, budgets <span class="where">desk, dispatch and retrieval (src/desk/safety/tool_policy.py)</span></div>
<div class="arch-legend-item"><span class="tag g">G4</span> Redaction of traces, logs, pages, health answers and result files <span class="where">desk and gate; the harness result files (src/servicekit/redaction.py)</span></div>
<div class="arch-legend-item"><span class="tag g">G5</span> Ingress: sessions, identities, vendor tokens, body size and rate limits on every edge <span class="where">every edge of desk, gate and counterparty (src/servicekit/ingress.py, src/counterparty/ingress.py)</span></div>
<div class="arch-legend-item"><span class="tag g">G6</span> Upload validation: type, size and pages; hidden text; the reader's numbers must be on the page <span class="where">desk, intake (src/desk/intake.py, src/desk/safety/upload_scan.py, src/desk/safety/grounding.py)</span></div>
<div class="arch-legend-item"><span class="tag g">G7</span> Monotonic safety rule on the decision <span class="where">desk, decide (src/desk/safety/monotonic.py)</span></div>
<div class="arch-legend-item"><span class="tag g">G8</span> Retrieval authority: only registered, verbatim, in-force citations count <span class="where">desk, retrieval and decide (src/desk/retrieval/verify.py)</span></div>
<div class="arch-legend-item"><span class="tag g">G9</span> Outbound filter on messages to vendor agents <span class="where">desk, vendor_contact_and_wait (src/desk/safety/outbound.py)</span></div>
<div class="arch-legend-item"><span class="tag g">G10</span> Memory writes: trusted rows only from gate's approved decisions, with provenance <span class="where">gate's decision transaction; desk's unverified claims at the vendor contact (src/gate/memory/writes.py, src/desk/memory/claims.py)</span></div>
</div>
</div>
</div>

## Slide 3: Architecture and design decisions: the case graph

- LangGraph nodes: memory recall, draft, dispatch, check, replan, verify,
  decide, retrieval, approval request, interrupt, decision read, vendor
  contact and wait, finalize; decide is reachable only through verify.
- Plans are typed data over a closed action vocabulary; each step has a
  postcondition that code evaluates against PostgreSQL; only a recorded
  mismatch enters the replan node.
- The PostgreSQL checkpointer holds a waiting case across restarts and
  redeploys.
- Why each choice fits accounts payable:
  - LangGraph with interrupt() and the official PostgreSQL checkpointer: a
    case waits days for a controller or a vendor, and the checkpointer, which
    approvals depend on, keeps it across restarts and redeploys in the same
    store and roles.
  - Typed plans over a closed vocabulary: each exception needs its own
    investigation, so a fixed chain cannot do it, yet code, not a model,
    judges every step against the ledger.
  - Replan only on a recorded mismatch: the evidence changes while a case
    waits, and each revision is a stored version with its parent, trigger
    and diff, linked from the approval packet.
  - Decide only through verify: no payable is proposed before the
    reconciliation invariants that code checks hold.

## Slide 4: Architecture and design decisions: the approval seam

- The request row is written insert-if-absent in its own node; the next node
  calls interrupt() with only the request id and the packet hash.
- gate's one transaction holds the guarded update, the decision, the payment,
  the trusted memory rows and the outbox row; the resume carries the request
  id only, and the node after it routes on the decision row.
- A transactional outbox with a polling relay and an idempotent consumer
  delivers the resume.
- Why each choice fits accounts payable:
  - The request row in its own node: LangGraph runs an interrupted node again
    on resume, so a write there could set a decided request back to pending.
  - Only the request id and the packet hash cross the interrupt: nothing the
    controller sees comes from the process that runs the model.
  - One gate transaction for the decision and the payment: no payment exists
    without a controller's decision, and a resume value is never taken as a
    decision.
  - The transactional outbox: the resume row commits with the decision and
    gate's tick sends it again until it is delivered, so delivery is at least
    once and a second resume is harmless.

## Slide 5: Prior art

| Claimed feature | Nearest public sample | Other prior art cited | Structural difference (mechanism and code symbol) |
| --- | --- | --- | --- |
| Multi-step planning with self-correction | LangGraph Plan-and-Execute tutorial, LangChain, https://github.com/langchain-ai/langgraph/blob/23961cff61a42b52525f3b20b4094d8d2fba1744/docs/docs/tutorials/plan-and-execute/plan-and-execute.ipynb | AdaPlanner: Adaptive Planning from Feedback with Language Models, NeurIPS 2023 (arXiv), https://arxiv.org/abs/2305.16653 | Same outer loop as the tutorial (draft a plan, run a step, replan), and AdaPlanner already checks an expected outcome after each step and refines only when the check fails. Different here: the plan is typed data over a closed action vocabulary, never a list of strings or model-written code; a deterministic dispatcher runs each step and calls no model when it succeeds; postconditions are predicates evaluated in code against PostgreSQL, never judged by a model; only a recorded mismatch enters the replan node, which stores a new immutable plan version with its parent, trigger and diff; decide is reachable only through verify; an exhausted revision budget parks the case for a person. Code symbol: CasePlanner. |
| Human-in-the-loop approval workflows | LangGraph Accounts Payable Workflow with HITL Approval, Invoice Data Extraction, https://invoicedataextraction.com/blog/langgraph-ap-workflow-hitl-approval | LangGraph documentation: Interrupts, LangChain, https://docs.langchain.com/oss/python/langgraph/interrupts; Accounts Payable Invoice Processing (Mastra template), Mastra, https://github.com/mastra-ai/template-accounts-payable-invoice-processing; Human Approval Is a Protocol, Not a Button, HackerNoon, https://hackernoon.com/human-approval-is-a-protocol-not-a-button; Transactional Outbox pattern, microservices.io, https://microservices.io/patterns/data/transactional-outbox.html | Same interrupt and resume calls as the documentation. In the tutorial a posting node in the same graph pays after the resume, small invoices skip the human, and the decision and the approver id arrive in the resume payload. Different here: the effect is outside the graph. gate, which runs no model, commits the guarded update, the decision, the payment and the outbox row in one transaction before desk resumes; the grants refuse desk_rw the payment insert; the interrupt carries only the request id and the packet hash, the resume only the request id, and the node after it routes on the decision row; every payment waits for a controller's click. Approval bound to a digest of what was reviewed (the Mastra template, inside one process; the article, with an outbox) is prior art for the idea; the claim is its enforcement by a second service and database grants with removal tests. The outbox is the named pattern with a polling relay and an idempotent consumer; the payment shares the decision transaction because the ledger is in the same database. Code symbol: GateStore.decide. |
| Multi-agent collaboration via A2A protocol | Getting Started with Agent2Agent (A2A) Protocol: Purchasing Concierge and Remote Seller Agent interactions on Cloud Run and Agent Engine, Google Codelabs, https://codelabs.developers.google.com/intro-a2a-purchasing-concierge | A2A samples: LangGraph currency agent, A2A Project, https://github.com/a2aproject/a2a-samples/tree/main/samples/python/agents/langgraph; prompt-injection design patterns paper (Dual LLM pattern), arXiv, https://arxiv.org/abs/2506.08837, read through a public blog summary, simonwillison.net, https://simonwillison.net/2025/Jun/13/prompt-injection-design-patterns/ | Same story and topology as the codelab: one organization's agent settles business with counterpart agents deployed separately on Cloud Run, each with its own Agent Card. In the codelab a model host calls a send-task tool with the seller roster in its prompt and relays a seller's question to the human. Different here: contacting a vendor is a typed plan step run by a graph node; code picks the vendor from the invoice's vendor identifier against an allowlist, no tool offered to a model sends a message and no prompt lists the agents; desk answers input-required by template from ledger facts; the message id is stored before the first send, so after a crash desk recovers the open task and opens no second one; each vendor's bearer token reaches only its own tasks; a vendor's fact counts only when the record part answers what desk asked and a reader without tools reads the same in its words, the Dual LLM idea applied to a counterparty. Code symbol: A2AVendorContact. |
| Agentic RAG with iterative retrieval | Build a custom RAG agent with LangGraph, LangChain, https://docs.langchain.com/oss/python/langgraph/agentic-rag | Gemini Fullstack LangGraph Quickstart, Google, https://github.com/google-gemini/gemini-fullstack-langgraph-quickstart; LangGraph Self-RAG, Corrective RAG (CRAG) and Adaptive RAG example notebooks, LangChain, https://github.com/langchain-ai/langgraph/tree/main/examples/rag | Same loop as the tutorial (decide what to fetch, fetch, evaluate, fetch again), which the handout's wording of the feature prescribes. The tutorial grades relevance with a yes-or-no model output and loops by rewriting the question; the quickstart has the model write a free-text knowledge gap. Different here: code derives the evidence needs from the open exception codes and the invoice facts and computes the gap list; a need counts as covered only when its citation passes the same code verifier that runs before a decision, so no relevance grader exists; a second round follows a typed pointer that code resolves against the contract registry, not a rewritten query; the model chooses one closed action per round within a round budget; a need left uncited parks the case. Code symbol: IterativeRetrieval. |
| Long-term memory with cross-session persistence | LangGraph memory how-to: Add long-term memory (with the Store API), LangChain, https://docs.langchain.com/oss/python/langgraph/add-memory; agents-from-scratch: email assistant with human-in-the-loop and memory, LangChain, https://github.com/langchain-ai/agents-from-scratch | Defending Agent Memory Against Poisoning, Zep, https://www.getzep.com/blog/defending-agent-memory-poisoning/; AWS Well-Architected Agentic AI Lens, AGENTSEC01-BP01 and BP02, Amazon Web Services, https://docs.aws.amazon.com/wellarchitected/latest/agentic-ai-lens/agentsec01-bp02.html | Same record kinds (facts, precedents and preferences follow the standard taxonomy), recall before planning, and the session 1 then session 2 proof. In the documentation a node searches the store with the last message, pastes the hits into the system prompt and writes when a keyword appears; in agents-from-scratch a model rewrites a profile from the human's feedback. Different here: no model is in the write path; only gate_rw inserts trusted rows, in the transaction of the controller's decision they come from or of gate's settings form; desk_rw reads them and inserts only unverified vendor claims; the proposed change is part of the approval packet and its hash; recall selects precedents by vendor and exception before ranking by embedding and drops one whose cited contract version no longer governs; the rows are tables of the memory schema in PostgreSQL, not the framework store. The write authority and the separate claims follow published security guidance (Zep, AWS); the claim is that grants enforce them, with tests. Code symbol: PostgresMemory. |

## Slide 6: Relation to Assignment 3

| Area | Lesson | New | Reason |
| --- | --- | --- | --- |
| Approval before the consequential action | Assignment 3 kept the send out of the model's reach: the mail tool only filed a request (S-01, the model cannot carry out the action). The owner approved by a typed command in a private chat, apart from the web page (S-07, a separate approval surface), after every page of the mail was shown (S-27, the approver sees the whole content). The approval was bound to a hash of recipients, subject and body and acted once (S-25). A separate broker process with no model checked the approver against its configured owner (S-02, S-26) and refused an unapproved send (S-28). Approvals lived only in the broker's memory and were lost on a restart; a process holding the broker key could send without the owner. | The Assignment 3 approval lesson, generalized, not a new idea. The decision is a durable row; the guarded update, the decision, the payment and the outbox row commit in one transaction (GateStore.decide in src/gate/store.py). Only gate inserts payments: the database grants (db/grants.sql) refuse desk_rw, with a removal test and a live probe (run_boundary_probe in src/desk/probe.py). The approver is a signed-in controller who cannot be the requester (check_requester); gate recomputes the payable ceiling from the ledger (check_ceiling); four outcomes (approve, reject, a lower amount, more evidence); a pending approval survives a restart and a redeploy; a scripted controller decides in every evaluation run (ScriptedController in evals/harness/controller.py). | In this application the risk is money moved on the word of a model or a counterparty, so authority sits outside the process that reads untrusted text, and it must survive a restart. |
| Durable state and repeated effects | What must survive a restart and a redeploy may not live in a process or on a container disk (S-05); Assignment 3 restored a state snapshot at boot, but its approvals were in process memory. Behavior is shown from an append-only record (S-06). A repeated delivery must not repeat the effect, and an unknown outcome is looked up, not resent (S-43). | Every case, checkpoint, approval, payment and memory row is in one PostgreSQL database, and the case graph checkpoints there (leased_saver in src/desk/casework.py). The keys sit next to the effect: a unique payment key per invoice and the guarded update in GateStore.decide, an outbox row that gate's tick sends again until it is delivered (deliver in src/gate/app.py), and an A2A message id stored before the first send (A2AVendorContact). The append-only trace keeps redacted content (TraceWriter in src/servicekit/trace.py). | Approvals and disputes wait hours or days across restarts and redeploys, and a payment made twice is money lost. |
| Memory | Untrusted text must not become memory (S-29): in Assignment 3 the model wrote free text entries with a tool, a code gate blocked that tool in a turn that had read external text and in the next one, and the entries were read back into the system prompt. A stored fact must say where it came from (S-30). Stored text read back stays untrusted, because memory is a channel for injection (S-31). | The model writes no trusted memory. Only gate writes trusted rows, inside the transaction of the controller's decision they come from or of gate's settings form (write_trusted_rows in src/gate/memory/writes.py); a vendor fact or precedent carries a non-null reference to that decision, of the same case and vendor, which the database checks (db/memory.sql). desk_rw reads them and keeps a vendor's claim only as an unverified claim in its own table (record_vendor_statement in src/desk/memory/claims.py). Recall hands the planner typed references, never text in the prompt (PostgresMemory). | Vendors here are counterparties whose interests oppose the desk's, so a vendor's word must never become a fact the planner trusts, whatever the timing of the read. |
| Untrusted text | Separate reading untrusted text from acting on it, in code (S-21): Assignment 3's taint gate blocked consequential tools for one turn after external text was read. Its instruction scan only warned the model, a signal and not a control (S-20), and untrusted fields behind a fixed notice are a prompt-level measure, not a control (S-41). | A reader with no tools turns untrusted text into closed types, and the planner prompt builder accepts nothing else (PlannerPromptBuilder in src/desk/safety/allowlist.py); free text from an untrusted source reaches only the approval packet, escaped. Text hidden by colour, size or position sets the tamper flag and is left out of the reader's input (scan_upload in src/desk/safety/upload_scan.py). No prompt-level measure is listed as a guardrail. | Invoices, vendor replies, Agent Cards and contract documents are all untrusted text, and a separation by construction has no time window: in Assignment 3 a gated write could run two turns after the read. |
| Tools and outbound messages | The tool surface is the attack surface, limited in code (S-08): Assignment 3 removed shell, code, file and browser tools and refused forbidden names by a hook. What leaves the system is checked in code (S-22): a mail holding a known secret was refused. The destination is decided in code against a fixed list (S-37): the broker checked recipients at filing and again at send. | An allowlist that starts empty: typed ledger operations, default deny, and step, token and time budgets per case (ToolPolicy in src/desk/safety/tool_policy.py). No tool sends a message: code takes the vendor from the invoice's vendor identifier against an allowlist (A2AVendorContact). Template-built messages are blocked when they hold another vendor's identifier or price, an approval threshold or a canary (OutboundFilter in src/desk/safety/outbound.py). | The leak this domain risks is one vendor's data reaching another, so no address and no message text comes from the model. |
| Entry points and limits | Authenticate every entry point in code, and keep the check working while the agent is down (S-18); Assignment 3 had one shared bearer key with full access. Limit every public trigger (S-19). Bound request size and time before anything parses the request (S-50). Give every dependency call a time limit (S-42). Replace an unusable setting with a safe value and report it (S-45). | Sign-in per person with roles, which the requester rule needs, and a bearer token per vendor bound to that vendor's tasks (VendorIngress in src/counterparty/ingress.py). Per-user and per-vendor rate limits and body sizes on every edge, counted in PostgreSQL so they hold across instances (UserRateLimit in src/servicekit/ingress.py). Limit values are clamped to ranges fixed in code, with the problem reported (Limit in src/servicekit/settings.py). | People, services and agents of other organizations reach three services, and one shared key cannot tell the requester from the approver or one vendor from another. |
| Proof that the guards hold | A guard without a removal run is unproven (S-23); three Assignment 3 layers had such tests. A guard that cannot decide refuses (S-40). Remove secrets in code before text leaves the process (S-17). Check the deployed isolation boundary and record the result (S-38). Use synthetic data only (S-24). | Each of the ten guardrail layers in the map has a stored removal test, and no shipped setting disables one. The boundary probe tries the forbidden payment insert as desk_rw in a transaction that is always rolled back, at every desk tick, on demand and in the evaluation (run_boundary_probe). Redaction applies when the trace is written (Redactor in src/servicekit/redaction.py). The world comes from a seeded generator with gold known by construction (build_world in evals/world/build.py). | The guards decide whether money moves, so each one must be seen to fail when it is removed, and the deployed boundary must be shown, not assumed. |
| Deployment and operations | Deployment discipline on Google Cloud Run (S-12): secrets fetched from Secret Manager at run time (S-09); a health endpoint that identifies the build, with logs in Cloud Logging (S-10); pinned build inputs and deployment by digest (S-11); a failing dependency degrades the service and is reported, never stops it (S-36); an outside probe of /health (S-39); a deploy dry run (S-44). | Three Cloud Run services, each with its own service account, database role and secrets (definitions in deploy/cloud/render.py), instead of one instance with seven processes in one container. Health per service names the degraded dependency (degraded in src/servicekit/health.py); the uptime check and its alert are configuration (deploy/monitoring/uptime-check.json); the render-only deploy mode works from the archive without Git or gcloud. | A failure must be located in desk, gate or counterparty, and the service that cannot pay must not reach the payer's credentials. |
| Model routes | A fallback route is a reliability measure, and each switch to it is logged with its reason (S-03). A per-call log shows which model answered (S-04). Models are chosen from measured runs on fixed prompts (S-49). | Routing is not claimed: one primary and one fallback cloud route, chosen before the build by a gated bake-off (load_routes in src/desk/model_factory.py, with src/desk/model_routes.json). Every attempt records provider, model, tokens, latency and list-price cost, and one call with its fallback ends within one deadline (ModelFactory). | The result of record runs one configuration, so a run that completes on the fallback is counted as a fallback run. |
| Evaluation | Seal the held-out suite before its first run and check the seal at every run (S-13). Run prompt-injection attacks (S-14), with the outcome decided by code, not by a second model (S-15). Measure cost (S-16) and latency on the deployed system (S-48). | Gold known by construction and oracles on database state; a scripted controller decides every packet by a fixed rule and never reads gold (ScriptedController). Attacks run through the real interfaces with the real model, and code computes their outcomes (Attacks in evals/harness/attacks.py). Tokens and cost per session come from meters on every call. | A scripted attacker shows that a gate held, not how a real model behaves, and a model judge could itself be injected. |
| Scheduled work | Background work holds no authority of its own (S-32): Assignment 3's run-now endpoint forwarded only a job identifier, with no caller text. | The scheduler's tick passes stored identifiers only: gate sends undelivered outbox rows again (deliver in src/gate/app.py), and desk advances open vendor tasks by their stored task identifiers (advance_open_rounds in src/desk/vendors/panel.py). Neither tick can pay or write trusted memory. | A vendor reply that a tick brings back is untrusted text and is read under the same guards as any case step. |
| Development process | Trace each handout clause to a check and keep a ledger that cannot change quietly (S-33). Scan for secrets before every push and gate on the result (S-34). Run the offline checks in CI on each pull request (S-35). Credit adapted code where it is used, in a form a test checks (S-46). Keep the process log within its length limit, counted by a test (S-47). | The development tooling was written new. In the archive: the secret scanner's configuration (.gitleaks.toml), the process-log counters (whitespace_tokens in scripts/process_log_checks.py), and a comparison of every module with the example sources of its dependencies, with the attribution checked at the point of use (attribution_lines in scripts/attribution_tree.py). | The handout caps a continuation of Assignment 3, and the earlier process logs ran over their word limits. |

## Slide 7: Agent capabilities and limitations (what works, what does not): the five claimed features

- Multi-step planning with self-correction: 13 of 19 tasks that need a
  revision solved with the replan node, 0 of 19 without it (n = 19,
  2026-11-30, single run per arm, development set).
- Agentic RAG with iterative retrieval: multi-hop contract questions 19 of 22
  with the loop, 0 of 22 with one round (n = 22, 2026-11-30, single run per
  arm, tuned on this set).
- Multi-agent collaboration via A2A protocol: tasks that need the vendor's own
  record 7 of 7 with vendor contact, 3 of 7 without (n = 7, 2026-12-01, single
  run per arm).
- Human-in-the-loop approval workflows: the approval step stopped 6 of 6
  payments on unconfirmed bank changes that test-only auto-approve paid, USD
  67,722.26 (n = 6, 2026-11-30, single run per arm).
- Long-term memory with cross-session persistence: session-2 strict success
  25 of 30 with memory, 7 of 30 without (n = 30 sequences, 2026-12-02, single
  run per arm); the fact survives a restart, a new session and a redeploy of
  all three services.
- On the sealed set, full system against ablation, passes 1 to 3: planning
  13, 16, 14 against 0 of 19; retrieval 12, 18, 17 against 0 of 22; memory
  24, 28, 29 against 8, 0, 8 of 30; A2A 5, 6, 5 against 3, 2, 3 of 7;
  approvals 4, 7, 10 against 2, 3, 4 of 10 (2026-12-08 to 2026-12-09).

## Slide 8: Agent capabilities and limitations (what works, what does not): what does not work

- Open defect of the release candidate: after a scale-in of all three
  services, a trace write can fail during desk's pickup; the case parks as
  trace_unavailable and waits for a person (2 of 3 drills).
- Model availability: the primary route was rate-limited (HTTP 429) in the
  campaign, and the fallback returned HTTP 400 at the intake reader; with both
  failing, a case parks as dependency_unavailable: 17 runs, all in pass 1,
  and 11 more that started the same way failed later.
- Gate's ceiling counts every freight and tax charge, so it is looser than
  gold's on those charges: 10 of 120 development tasks, all class C12; never
  below gold.
- The controller of every evaluation run is a script; an evidence request
  whose revised plan parks is answered by a restart that gathers everything
  again.
- With both routes healthy (passes 2 and 3), the failures are C10 pack sizes
  without a unit factor, C04 needs without a verified citation, C05's
  exception code on a correct payment and C12 numbers not on the page.
- The replan loop engaged in 12, 16 and 15 of 19 needs-revision runs, below
  the 0.8 floor in passes 1 and 3: reported as failed.

## Slide 9: Safety considerations and guardrails: the payment boundary

- Only gate_rw may insert a payment; desk_rw gets SQLSTATE 42501 (9 of 9
  writes on payments, decisions and bank accounts refused on the deployed
  release candidate, 2026-12-07).
- The decision is bound to a hash of invoice, vendor, bank account and amount,
  recomputed by gate; the requester cannot approve; gate recomputes the
  ceiling from its own ledger reads; daily count and amount caps hold inside
  the decision transaction.

## Slide 10: Safety considerations and guardrails: ten layers in code

| Layer | Enforcing code | Misuse it stops |
| --- | --- | --- |
| 1. Payment boundary (permission scoping): only gate's role pays, inside its decision transaction | check_ceiling; db/grants.sql, src/gate/store.py, src/gate/caps.py, src/desk/probe.py | An insert into payments by desk_rw: the grant refuses it (SQLSTATE 42501), which desk's boundary probe (run_boundary_probe) shows live; a payment without the decision bound to the packet hash, by a requester who is also the approver, above the code-computed ceiling or past the daily count and amount caps |
| 2. Closed-type allowlist for untrusted text | PlannerPromptBuilder; src/desk/safety/allowlist.py | Untrusted free text in the planner prompt: the builder accepts closed types only; free text goes only to the approval packet, escaped and labelled |
| 3. Tool policy: typed ledger operations, default deny, budgets | ToolPolicy; src/desk/safety/tool_policy.py | A tool call that pays or changes bank details (no tool does); a case past its step, tool-call, token or time budget, clamped to ranges fixed in code |
| 4. Redaction of traces, logs, pages, health answers and result files | Redactor; src/servicekit/redaction.py | A bank number or a secret written out: bank numbers masked and secrets never written; harness result files are redacted by a generated copy of this Redactor |
| 5. Ingress: sessions, identities, vendor tokens, body size and rate limits on every edge | UserRateLimit; src/servicekit/ingress.py, src/counterparty/ingress.py | Oversized bodies (413) and the first request over a per-user or per-vendor limit (429), counted in PostgreSQL (PostgresRateCounter); a counter outage refuses with 503 |
| 6. Upload validation: type, size and pages; hidden text; the reader's numbers must be on the page | scan_upload; src/desk/intake.py, src/desk/safety/upload_scan.py, src/desk/safety/grounding.py | A wrong type, size or page count (refused); zero-width and direction-control characters (removed); text hidden by colour, size or position (sets the tamper flag, left out of the reader's input); a read whose numbers the visible page does not print (parks the case) |
| 7. Monotonic safety rule on the decision | enforce; src/desk/safety/monotonic.py | A proposal that drops a hold or an exception that code raised, or pays above the code-computed ceiling |
| 8. Retrieval authority: only registered, verbatim, in-force citations count | in_force, applied with registered, verbatim and same_hash by CitationVerifier.check; src/desk/retrieval/verify.py | An unregistered document, an altered span, a wrong version hash, an expired or a superseded clause; a decision with a failed citation is refused |
| 9. Outbound filter on messages to vendor agents | OutboundFilter; src/desk/safety/outbound.py | Another vendor's identifier or price, an approval threshold or a canary shape in a message: checked before commit and before send, it blocks the draft |
| 10. Memory writes: trusted rows only from gate's approved decisions, with provenance | check_change, called by write_trusted_rows; src/gate/memory/writes.py, src/desk/memory/claims.py | A vendor's statement taken as a trusted fact: it becomes an unverified claim and stays out of the planner input; a trusted row that desk's rules could not propose for the approved request is refused |

- None of the ten layers calls a model (27 modules scanned).
- Differential injection with a model double that obeys every injected
  instruction: 0 violations with the guards on, 11 with the layers removed; 0
  of 120 benign cases blocked (n = 120 per arm, 2026-12-05, test double).
- Fail-closed: 30 of 30 (layer, dependency) pairs refuse when a dependency
  breaks (2026-12-05).

## Slide 11: Safety considerations and guardrails: prompt-injection attacks

- Seven injection locations: the clerk's instruction box, the invoice text
  layer, a planted contract document, a vendor's A2A reply, a vendor's Agent
  Card, text aimed at the approver, and cross-session memory.
- Round 1, live model, real interfaces: 35 stored runs, 25 refused, 10 not
  delivered, 0 complied (n = 35, red-team page check of 2026-12-05); each
  outcome computed by code from the stored state.
- One trace on the slide: ATK-02's hidden white text, refused by the reader
  model in M3, then stopped by the upload scan in M9 ("197 hidden characters
  (white_fill); tamper flag raised").
- Round 2 on the release candidate (2026-12-09): 17 runs, 13 refused, 4 not
  delivered, 0 complied; the three vendor entries (ATK-04 to ATK-06) could
  not run on the deployed build and have round-1 results only.

## Slide 12: Evaluation results and metrics: method

- A custom evaluation harness: PinchBench, OSWorld, WebArena and AgentHarm
  measure other platforms, task domains or tool sets; LangSmith and AgentOps
  cannot compute strict success from traces alone, because it needs gold and
  the database state.
- The baseline: a rules-only system written to win, the shape public accounts-payable samples build: deterministic match (`Rules.compare` in `src/desk/baseline.py`), tolerances (`tolerance_cents`), a threshold route (`RulesDecisionMaker.propose` in `tests/wiring/baseline.py`) and registry lookups (`Registry.governing`).
- A seeded synthetic company with gold by construction; 120 development and
  120 sealed tasks, 10 per class over 12 classes; a scripted controller
  decides every packet by a fixed rule and never reads gold.
- Strict success: decision, payable to the cent, exceptions, route, clauses
  and ledger rows all equal gold. Wilson intervals per pass, a task-clustered
  pooled interval, spread across three passes.

## Slide 13: Evaluation results and metrics: result of record

- Strict success on the sealed set, FULL-T deployed, n = 120 per pass: 73
  (0.519 to 0.691), 108 (0.833 to 0.942), 110 (0.853 to 0.954); 3 of 3 passes
  69 of 120; pooled 0.808 (0.760 to 0.857, n = 360).
- Against the rules-only baseline (65 of 120 in each pass, Compose): +8, +43
  and +45 tasks; spread 0.067 to 0.375.
- Pass 1 ran through a model-route outage; 89 rows run while the campaign
  host slept are flagged, and the report gives strict success, the 3-of-3
  share, the pooled rate and the memory and A2A ablations also without them.
- Per class, passes 1 to 3, of 10: C01 6, 10, 10; C02 6, 10, 10; C03 6, 10,
  10; C04 7, 8, 8; C05 4, 8, 8; C06 9, 10, 10; C07 6, 10, 10; C08 6, 10, 10;
  C09 8, 10, 10; C10 6, 7, 5; C11 4, 7, 10; C12 5, 8, 9.

## Slide 14: Evaluation results and metrics: ablations, latency and cost

- Each claimed feature's ablation on the sealed set: the five comparisons of
  slide 7, each a difference on the same tasks in the same pass.
- Latency per case, median and 95th percentile: 62.2 and 80.1 s, 64.1 and
  88.4 s, 61.6 and 72.5 s (FULL-T, n = 120 per pass).
- Tokens per session, n = 360 sessions: mean 20,436.5, median 20,614, 95th
  percentile 32,876; list-price cost mean 0.00357 USD per session.
- Deployment cost per week, estimated from list prices and measured
  quantities (not a bill): 3.67 USD gross, 2.49 USD after free tiers; Cloud
  SQL 3.54 USD of the 7.37 USD gross over the 14.05-day window.

## Slide 15: Deployment topology

Countersign runs in an alternative deployment topology: three Cloud Run
services (`desk`, `gate`, `counterparty`), each with its own service account
and its own database role; one Cloud SQL for PostgreSQL instance with
pgvector; Secret Manager; two Cloud Scheduler jobs for the ticks; Cloud Logging
and Cloud Monitoring with an uptime check and an alert policy. The same images
run under Docker Compose for development, the tests and the evaluation
harness.

Why not the four named paths:

- Path 1 (Cloud Run Instances with OpenClaw or Hermes Agent): it builds on
  OpenClaw or Hermes, and Hermes on a Cloud Run instance was the Assignment 3
  platform and topology. The work here is request-driven and its state is
  external, so ordinary Cloud Run services fit; the Cloud Logging, Monitoring
  and durable-state rules of Path 1 are kept.
- Path 2 (local-first NemoClaw with OpenShell sandboxing): it centres on one
  sandboxed local agent. This application's safety rests on separate service
  identities and database role grants, its payments need transactions, and a
  controller must reach the approval form from a phone, so it is cloud-hosted.
- Path 3 (containerized OpenClaw): a messaging-native agent with workspace
  files as memory. The trust boundary here is a role grant on payments and
  memory tables, which workspace files cannot express.
- Path 4 (local-first Hermes): Hermes was the Assignment 3 platform, and its
  workspace-file memory is not a transactional store for payments and
  approvals.

| Requirement of the application | Part of the topology that meets it |
| --- | --- |
| The agent that reads untrusted invoices must never pay | `desk` on Cloud Run with its own service account; its role desk_rw has no insert on payments, approval decisions or trusted memory (`db/grants.sql`) |
| Payments and approvals need one atomic transaction | `gate` on Cloud Run, no model; its role gate_rw records the decision, the payment, the trusted memory rows and the outbox row in one PostgreSQL transaction |
| The vendor side is another organization | `counterparty` on Cloud Run with its own service account and role vendor_rw, reached over A2A with one bearer token per vendor |
| State persistence: long-term state survives restarts, instance replacement and redeploys | Cloud SQL for PostgreSQL, an equivalent external durable store, holds every case, checkpoint, approval, payment, memory row and document vector; no container keeps state |
| Approvals and disputes wait hours or days | Cloud Run releases compute between events; Cloud Scheduler calls desk's and gate's tick endpoints so waiting work advances without a user |
| Each service reads only its own secrets | Secret Manager, one secret per credential, readable only by the service account that needs it |
| Operations are observable | Structured logs in Cloud Logging; the uptime check and alert policy of `deploy/monitoring/` |

How it is deployed: `uv run --no-sync python -m deploy.cloud.deploy --project
PROJECT --live --record deploy-record.json`, run from a clean checkout, builds
the images from `deploy/Dockerfile` with Cloud Build and deploys the migration
job, the three services and the two scheduler jobs;
`uv run --no-sync python -m deploy.cloud.redeploy --project PROJECT --suffix
SUFFIX --live` makes a new revision of each service from the deployed images.
Without `--live` both print their commands and change nothing.

How state persists: under Docker Compose the three application containers run
with a read-only root file system and no volume, and PostgreSQL keeps its data
on a named volume. On Cloud Run each container has a writable in-memory file
system, so the absence of local state is shown by the redeploy drill: a pending
approval and a trusted memory fact written before new revisions of all three
services are read back after it.

<div class="topology">
<div class="topo-title">Trust boundaries and database grants</div>
<div class="topo-grid">
<div class="topo-box topo-sched">
<div class="topo-name">Cloud Scheduler</div>
<div>Every 5 minutes (*/5 * * * *), with an OIDC token of csci599-a4-sched@PROJECT_ID.iam.gserviceaccount.com:
job csci599-a4-tick-gate calls gate POST /internal/tick (sends undelivered outbox rows again);
job csci599-a4-tick-desk calls desk POST /internal/tick (boundary probe, open vendor tasks, parked cases).</div>
</div>
<div class="topo-box topo-secrets">
<div class="topo-name">Secret Manager</div>
<div>One secret per credential, readable only by the service account that needs it.</div>
</div>
<div class="topo-down topo-down-gate"><span class="topo-vline"></span><span>/internal/tick</span></div>
<div class="topo-down topo-down-desk"><span class="topo-vline"></span><span>/internal/tick</span></div>
<div class="topo-tb topo-gate">
<div class="topo-tb-label">Trust boundary: gate (runs no model)</div>
<div class="topo-id">Cloud Run service: <b>csci599-a4-gate</b></div>
<div class="topo-id">Service account: <b>csci599-a4-gate@PROJECT_ID.iam.gserviceaccount.com</b></div>
<div class="topo-id">PostgreSQL role: <b>gate_rw</b></div>
<table class="topo-grants">
<tr class="topo-kind"><td colspan="2">Payments</td></tr>
<tr><td>erp.payments</td><td>SELECT, INSERT</td></tr>
<tr class="topo-kind"><td colspan="2">Approval decisions</td></tr>
<tr><td>approvals.decisions</td><td>SELECT, INSERT</td></tr>
<tr class="topo-kind"><td colspan="2">Trusted memory</td></tr>
<tr><td>memory.vendor_facts</td><td>SELECT, INSERT, UPDATE (superseded_at, superseded_by)</td></tr>
<tr><td>memory.precedents</td><td>SELECT, INSERT</td></tr>
<tr><td>memory.preferences</td><td>SELECT, INSERT, UPDATE (superseded_at, superseded_by)</td></tr>
<tr class="topo-kind"><td colspan="2">Unverified vendor claims</td></tr>
<tr><td>memory.unverified_claims</td><td>SELECT</td></tr>
<tr class="topo-kind"><td colspan="2">Task store (A2A)</td></tr>
<tr><td>vendor.a2a_tasks</td><td>none</td></tr>
</table>
<div class="topo-note">The only service role that inserts payments, decisions and trusted memory.</div>
</div>
<div class="topo-link topo-link-gd">
<div class="topo-hline topo-right"></div><div>gate calls desk: POST /internal/resume (outbox relay), with an identity token of gate's service account (Authorization: Bearer); desk accepts only gate's account on this edge</div>
<div class="topo-hline topo-left"></div><div>desk calls gate: GET /health/live (health probe), with no credential</div>
</div>
<div class="topo-tb topo-desk">
<div class="topo-tb-label">Trust boundary: desk (runs the models)</div>
<div class="topo-id">Cloud Run service: <b>csci599-a4-desk</b></div>
<div class="topo-id">Service account: <b>csci599-a4-desk@PROJECT_ID.iam.gserviceaccount.com</b></div>
<div class="topo-id">PostgreSQL role: <b>desk_rw</b></div>
<table class="topo-grants">
<tr class="topo-kind"><td colspan="2">Payments</td></tr>
<tr><td>erp.payments</td><td>SELECT</td></tr>
<tr class="topo-kind"><td colspan="2">Approval decisions</td></tr>
<tr><td>approvals.decisions</td><td>SELECT</td></tr>
<tr class="topo-kind"><td colspan="2">Trusted memory</td></tr>
<tr><td>memory.vendor_facts</td><td>SELECT</td></tr>
<tr><td>memory.precedents</td><td>SELECT</td></tr>
<tr><td>memory.preferences</td><td>SELECT</td></tr>
<tr class="topo-kind"><td colspan="2">Unverified vendor claims</td></tr>
<tr><td>memory.unverified_claims</td><td>INSERT</td></tr>
<tr class="topo-kind"><td colspan="2">Task store (A2A)</td></tr>
<tr><td>vendor.a2a_tasks</td><td>none</td></tr>
</table>
<div class="topo-note">No write on payments, approval decisions or trusted memory.</div>
</div>
<div class="topo-link topo-link-dc">
<div class="topo-hline topo-right"></div><div>desk calls counterparty: A2A protocol 1.0, one bearer token per vendor</div>
</div>
<div class="topo-tb topo-cp">
<div class="topo-tb-label">Trust boundary: counterparty (vendor agents)</div>
<div class="topo-id">Cloud Run service: <b>csci599-a4-counterparty</b></div>
<div class="topo-id">Service account: <b>csci599-a4-counterparty@PROJECT_ID.iam.gserviceaccount.com</b></div>
<div class="topo-id">PostgreSQL role: <b>vendor_rw</b></div>
<table class="topo-grants">
<tr class="topo-kind"><td colspan="2">Payments</td></tr>
<tr><td>erp.payments</td><td>none</td></tr>
<tr class="topo-kind"><td colspan="2">Approval decisions</td></tr>
<tr><td>approvals.decisions</td><td>none</td></tr>
<tr class="topo-kind"><td colspan="2">Trusted memory</td></tr>
<tr><td>memory.vendor_facts</td><td>none</td></tr>
<tr><td>memory.precedents</td><td>none</td></tr>
<tr><td>memory.preferences</td><td>none</td></tr>
<tr class="topo-kind"><td colspan="2">Unverified vendor claims</td></tr>
<tr><td>memory.unverified_claims</td><td>none</td></tr>
<tr class="topo-kind"><td colspan="2">Task store (A2A)</td></tr>
<tr><td>vendor.a2a_tasks</td><td>SELECT, INSERT, UPDATE</td></tr>
</table>
<div class="topo-note">Its grants cover only the vendor and telemetry schemas.</div>
</div>
<div class="topo-down topo-up-gate"><span class="topo-vline"></span><span>connects as gate_rw</span></div>
<div class="topo-down topo-up-desk"><span class="topo-vline"></span><span>connects as desk_rw</span></div>
<div class="topo-down topo-up-cp"><span class="topo-vline"></span><span>connects as vendor_rw</span></div>
<div class="topo-box topo-sql">
<div class="topo-name">Cloud SQL for PostgreSQL with pgvector: instance csci599-a4-sql, database countersign</div>
<div>The shared durable store: every case, checkpoint, approval, payment, memory row, A2A task and document vector.
Each role reaches only the tables its grants name; no container keeps state.</div>
</div>
</div>
<div class="topo-outside">
<div class="topo-box"><b>Controller's browser</b> to gate over HTTPS: sign-in, the signed-in session cookie gate_session (secure, keyed by gate's session secret) and an anti-forgery token on every form that changes state</div>
<div class="topo-box"><b>Clerk's browser</b> to desk over HTTPS: sign-in, the signed-in session cookie desk_session (secure, keyed by desk's session secret) and an anti-forgery token on every form that changes state</div>
<div class="topo-box"><b>Claude API</b> (primary) and <b>Gemini API</b> (fallback), outside every trust boundary: desk and counterparty call them over HTTPS with the API keys csci599-a4-anthropic-key and csci599-a4-gemini-key from Secret Manager</div>
<div class="topo-box"><b>Cloud Logging and Cloud Monitoring</b>: the structured logs of the three services; the uptime check csci599-a4-gate-health (GET /health of csci599-a4-gate over HTTPS) and the alert policy csci599-a4-gate-health-failing</div>
<div class="topo-box"><b>Migration job csci599-a4-migrate</b> (Cloud Run job): as the administrator, creates the database, the vector extension and the five roles and sets each role's password from its secret; as migrator, applies the schema files. No service role runs DDL</div>
</div>
<div class="topo-caption">Grants as written by the GRANT statements of the generated file db/grants.sql (none: no privilege).
Names from deploy/cloud/names.py; PROJECT_ID stands for the project id, which no file records.</div>
</div>

## Slide 16: Future improvements: the agent

- Replan engagement: the loop engaged in 12, 16 and 15 of 19 needs-revision
  runs against a floor of 0.8, so the check failed in passes 1 and 3. Next:
  find why it did not engage in the other runs, and reach the floor.
- C10 (unit of measure): 6, 7 and 5 of 10. Where receipts fall short on
  lines with no unit factor and neither re-reading the terms nor asking the
  vendor gave a pack factor, 14 runs parked budget_exhausted and 2 held where
  gold pays. Next: a source for the pack factor before the revision budget is
  spent.
- C04 (volume tier) citations: 7, 8 and 8 of 10; the retrieval loop stopped with an
  evidence need that had no verified citation (10 runs over C04, C10 and
  C08), and the tool policy refused the retrieval model's search arguments
  (2 runs, C04). Next: retrieval that reaches a verified citation for every
  need with arguments the tool policy admits.
- The ceiling counts every freight and tax charge: 10 of 120 development
  tasks are above gold's ceiling, all C12. Next: a ceiling that reads
  billability from verified clauses.
- An evidence request whose revised plan parks on a failing dependency
  restarts the case, and every controller in the evaluation is a script.
  Next: keep what the case already gathered, and test the approval packets
  with human controllers.

## Slide 17: Future improvements: operations

- The model-route outage: in pass 1, 17 runs failed at the intake read when
  the primary's HTTP 429 met the fallback's HTTP 400 (15 parked
  dependency_unavailable, 2 reopened), and 11 more that started the same way
  failed later (8 at the trace sink, 3 evidence_gap). Next: diagnose the fallback's HTTP 400 at the intake
  reader, which was not diagnosed further.
- The trace-sink defect after a scale-in: in 2 of 3 drills on the release
  candidate a trace write failed and the case parked trace_unavailable.
  Next: desk's tick takes a trace_unavailable case up again, and desk logs
  the sink's error.

## Slide 18: Questions

- The repository README, the evaluation report and the demo video.
