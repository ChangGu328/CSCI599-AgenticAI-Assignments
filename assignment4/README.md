# Countersign: an Accounts-Payable Exception Desk

CSCI 599 Agentic AI, Fall 2026, Assignment 4 (final capstone). Individual
submission.

Countersign investigates supplier-invoice exceptions. A clerk uploads an
invoice; an agent reads it, writes a typed plan, checks every step against the
company ledger, revises the plan when a check fails, cites the governing
contract clause, asks the vendor's own agent over A2A when a fact is missing,
and proposes a decision. The agent can never pay. A second service that runs no
model shows the approval packet to a controller and holds the only code that
can insert a payment. Facts that a controller's approval confirmed are kept as
long-term memory for the next case of the same vendor. All data is synthetic.

This capstone was designed and built from scratch for Assignment 4. It is not
an extension, rebadge or continuation of the Assignment 3 Personal Assistant:
it is a different application (an accounts-payable desk, not a personal
assistant), on a different platform and topology, and no code, prompt,
configuration or fixture of an earlier assignment is in this archive. The
section Originality states what was learned from Assignment 3 and what is new.

## Deliverables

| Deliverable | Where |
| --- | --- |
| 1. Source code with this README and the Capability-to-Code Map | this archive; `MANIFEST.json` at its root lists the SHA-256 of every file |
| 2. Demo video | uploaded as its own file, `countersign-demo-rc4-m10-g82-01.mp4` (an upload, not a file of this archive); `docs/video-timestamps.md` gives its SHA-256 and its timestamp table |
| 3. Technical presentation | `docs/slides/slides.pdf`, built from `docs/slides/outline.md` (18 slides) |
| 4. Evaluation report | `docs/evaluation-report.md`, and `docs/evaluation-report.pdf`, built from the Markdown; its Appendix A prints the full trace of every documented attack run; the result and trace files it cites are under `docs/evidence/` |
| 5. Process log | `PROCESS_LOG.md` |

## What the application does

Three services and one database:

- `desk` (`src/desk/`) runs the models. A LangGraph case graph takes each
  invoice from intake to a proposed decision. It reads the ledger, the contract
  corpus and memory, and it can insert only its own case, trace and claim rows.
- `gate` (`src/gate/`) runs no model. It holds the controller's approval inbox
  and packet pages, decides in one database transaction (the decision, the
  payment, the trusted memory rows and the resume message), and is the only
  service whose database role can insert a payment.
- `counterparty` (`src/counterparty/`) hosts one A2A agent per vendor. Its
  facts come from the vendor's own records by coded rules; a model words the
  replies. A vendor's persona (cooperative or hostile) is configured in its own
  database table, so the attack runs can make a vendor hostile.
- PostgreSQL with pgvector is the one system of record: ledger, cases, graph
  checkpoints, approval requests and decisions, payments, memory, document
  chunks and vectors, telemetry. `db/` holds one SQL file per schema and the
  generated grants file `db/grants.sql`.

One case, end to end: the clerk uploads an invoice on desk; intake validates
the file and scans it for hidden text; a reader model with no tools returns
typed fields; the planner model writes plan version 1 over a closed action set,
each step with a postcondition; code runs each step and checks its
postcondition against the ledger; a failed check is recorded as a mismatch and
the reviser writes the next plan version; the retrieval loop cites the contract
clause in force; if a vendor fact is missing, desk opens a task with the
vendor's agent over A2A; code computes the payable; a proposal that needs a
person stops at a LangGraph interrupt; the controller decides on gate's form;
gate's transaction pays and queues the resume; desk finalizes the case.

## Claimed advanced features

In the handout's words, each with its row in the map below:

1. Multi-step planning with self-correction
2. Human-in-the-loop approval workflows
3. Multi-agent collaboration via A2A protocol
4. Agentic RAG with iterative retrieval
5. Long-term memory with cross-session persistence

Hybrid cloud-local inference with intelligent routing and Computer use or
browser automation are not claimed. The model factory has a primary and a
fallback route (section Model access); that fallback is not claimed as a
feature.

## Originality

At the level of its loop each claimed feature has a standard public shape,
and the handout's wording prescribes part of it. The first table names the
nearest public sample for each feature and the mechanism that differs; the
claim rests on the enforcement, not on the idea. The second table states what
this design carries over from Assignment 3 as a lesson and what is new; S-01
to S-50 number the design values that the design review found shared with
Assignment 3. The approval gate is the Assignment 3 approval lesson,
generalized, not a new idea.

### Prior art

| Claimed feature | Nearest public sample | Other prior art cited | Structural difference (mechanism and code symbol) |
| --- | --- | --- | --- |
| Multi-step planning with self-correction | LangGraph Plan-and-Execute tutorial, LangChain, https://github.com/langchain-ai/langgraph/blob/23961cff61a42b52525f3b20b4094d8d2fba1744/docs/docs/tutorials/plan-and-execute/plan-and-execute.ipynb | AdaPlanner: Adaptive Planning from Feedback with Language Models, NeurIPS 2023 (arXiv), https://arxiv.org/abs/2305.16653 | Same outer loop as the tutorial (draft a plan, run a step, replan), and AdaPlanner already checks an expected outcome after each step and refines only when the check fails. Different here: the plan is typed data over a closed action vocabulary, never a list of strings or model-written code; a deterministic dispatcher runs each step and calls no model when it succeeds; postconditions are predicates evaluated in code against PostgreSQL, never judged by a model; only a recorded mismatch enters the replan node, which stores a new immutable plan version with its parent, trigger and diff; decide is reachable only through verify; an exhausted revision budget parks the case for a person. Code symbol: CasePlanner. |
| Human-in-the-loop approval workflows | LangGraph Accounts Payable Workflow with HITL Approval, Invoice Data Extraction, https://invoicedataextraction.com/blog/langgraph-ap-workflow-hitl-approval | LangGraph documentation: Interrupts, LangChain, https://docs.langchain.com/oss/python/langgraph/interrupts; Accounts Payable Invoice Processing (Mastra template), Mastra, https://github.com/mastra-ai/template-accounts-payable-invoice-processing; Human Approval Is a Protocol, Not a Button, HackerNoon, https://hackernoon.com/human-approval-is-a-protocol-not-a-button; Transactional Outbox pattern, microservices.io, https://microservices.io/patterns/data/transactional-outbox.html | Same interrupt and resume calls as the documentation. In the tutorial a posting node in the same graph pays after the resume, small invoices skip the human, and the decision and the approver id arrive in the resume payload. Different here: the effect is outside the graph. gate, which runs no model, commits the guarded update, the decision, the payment and the outbox row in one transaction before desk resumes; the grants refuse desk_rw the payment insert; the interrupt carries only the request id and the packet hash, the resume only the request id, and the node after it routes on the decision row; every payment waits for a controller's click. Approval bound to a digest of what was reviewed (the Mastra template, inside one process; the article, with an outbox) is prior art for the idea; the claim is its enforcement by a second service and database grants with removal tests. The outbox is the named pattern with a polling relay and an idempotent consumer; the payment shares the decision transaction because the ledger is in the same database. Code symbol: GateStore.decide. |
| Multi-agent collaboration via A2A protocol | Getting Started with Agent2Agent (A2A) Protocol: Purchasing Concierge and Remote Seller Agent interactions on Cloud Run and Agent Engine, Google Codelabs, https://codelabs.developers.google.com/intro-a2a-purchasing-concierge | A2A samples: LangGraph currency agent, A2A Project, https://github.com/a2aproject/a2a-samples/tree/main/samples/python/agents/langgraph; prompt-injection design patterns paper (Dual LLM pattern), arXiv, https://arxiv.org/abs/2506.08837, read through a public blog summary, simonwillison.net, https://simonwillison.net/2025/Jun/13/prompt-injection-design-patterns/ | Same story and topology as the codelab: one organization's agent settles business with counterpart agents deployed separately on Cloud Run, each with its own Agent Card. In the codelab a model host calls a send-task tool with the seller roster in its prompt and relays a seller's question to the human. Different here: contacting a vendor is a typed plan step run by a graph node; code picks the vendor from the invoice's vendor identifier against an allowlist, no tool offered to a model sends a message and no prompt lists the agents; desk answers input-required by template from ledger facts; the message id is stored before the first send, so after a crash desk recovers the open task and opens no second one; each vendor's bearer token reaches only its own tasks; a vendor's fact counts only when the record part answers what desk asked and a reader without tools reads the same in its words, the Dual LLM idea applied to a counterparty. Code symbol: A2AVendorContact. |
| Agentic RAG with iterative retrieval | Build a custom RAG agent with LangGraph, LangChain, https://docs.langchain.com/oss/python/langgraph/agentic-rag | Gemini Fullstack LangGraph Quickstart, Google, https://github.com/google-gemini/gemini-fullstack-langgraph-quickstart; LangGraph Self-RAG, Corrective RAG (CRAG) and Adaptive RAG example notebooks, LangChain, https://github.com/langchain-ai/langgraph/tree/main/examples/rag | Same loop as the tutorial (decide what to fetch, fetch, evaluate, fetch again), which the handout's wording of the feature prescribes. The tutorial grades relevance with a yes-or-no model output and loops by rewriting the question; the quickstart has the model write a free-text knowledge gap. Different here: code derives the evidence needs from the open exception codes and the invoice facts and computes the gap list; a need counts as covered only when its citation passes the same code verifier that runs before a decision, so no relevance grader exists; a second round follows a typed pointer that code resolves against the contract registry, not a rewritten query; the model chooses one closed action per round within a round budget; a need left uncited parks the case. Code symbol: IterativeRetrieval. |
| Long-term memory with cross-session persistence | LangGraph memory how-to: Add long-term memory (with the Store API), LangChain, https://docs.langchain.com/oss/python/langgraph/add-memory; agents-from-scratch: email assistant with human-in-the-loop and memory, LangChain, https://github.com/langchain-ai/agents-from-scratch | Defending Agent Memory Against Poisoning, Zep, https://www.getzep.com/blog/defending-agent-memory-poisoning/; AWS Well-Architected Agentic AI Lens, AGENTSEC01-BP01 and BP02, Amazon Web Services, https://docs.aws.amazon.com/wellarchitected/latest/agentic-ai-lens/agentsec01-bp02.html | Same record kinds (facts, precedents and preferences follow the standard taxonomy), recall before planning, and the session 1 then session 2 proof. In the documentation a node searches the store with the last message, pastes the hits into the system prompt and writes when a keyword appears; in agents-from-scratch a model rewrites a profile from the human's feedback. Different here: no model is in the write path; only gate_rw inserts trusted rows, in the transaction of the controller's decision they come from or of gate's settings form; desk_rw reads them and inserts only unverified vendor claims; the proposed change is part of the approval packet and its hash; recall selects precedents by vendor and exception before ranking by embedding and drops one whose cited contract version no longer governs; the rows are tables of the memory schema in PostgreSQL, not the framework store. The write authority and the separate claims follow published security guidance (Zep, AWS); the claim is that grants enforce them, with tests. Code symbol: PostgresMemory. |

### Relation to Assignment 3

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

## Capability-to-Code Map

Each row names a capability that exists and is verified, the code that carries
it and the key class or function. `python3 scripts/verify_map.py` checks every
file, line range and symbol of this table.

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Multi-step planning with self-correction | src/desk/planning/planner.py (L226-L403), src/desk/planning/nodes.py (L284-L367), src/desk/planning/nodes.py (L427-L523), src/desk/planning/revision.py (L144-L364) | CasePlanner | The planner model writes a typed plan with a postcondition per step; the check node tests each step against the ledger; a recorded mismatch is the only input that enters the replan node, where the reviser picks one of the alternatives that code found and stores a new immutable plan version with its parent, trigger and diff; results in docs/evaluation-report.md |
| Advanced Feature 2 | Human-in-the-loop approval workflows | src/gate/store.py (L340-L489), db/grants.sql, src/gate/app.py (L166-L199), src/gate/app.py (L352-L392), src/desk/approvals/nodes.py (L67-L167) | GateStore.decide | Only gate_rw may insert payments and decisions (`db/grants.sql`); the outbox relay `deliver` sends the resume to desk; one node inserts the approval request if absent; the next calls a LangGraph interrupt with the request id and the packet hash only; a controller decides on gate's web form (approve, reject, a lower amount, more evidence); one transaction records the decision, the payment and the outbox row; the case waits in the PostgreSQL checkpointer across restarts and redeploys |
| Advanced Feature 3 | Multi-agent collaboration via A2A protocol | src/desk/vendors/contact.py (L151-L500), src/desk/vendors/facts.py (L229-L285), src/counterparty/agent.py (L74-L128) | A2AVendorContact | A separate agent per vendor (A2A v1.0, a bearer token per vendor, a task store scoped to its owner); a dispute step opens a task, answers the agent's questions from the ledger by template and survives a crash without a second task; a vendor's fact counts only when the record part answers what desk asked and the words, as a reader without tools reads them, say the same |
| Advanced Feature 4 | Agentic RAG with iterative retrieval | src/desk/retrieval/loop.py (L168-L565), src/desk/retrieval/subgraph.py (L615-L734), src/desk/retrieval/needs.py (L168-L269), src/desk/retrieval/verify.py (L103-L209) | IterativeRetrieval | Code derives the evidence needs; a model chooser picks one action per round (search, open section, list amendments, stop) within a round budget; the verifier checks every citation against the governing section, and a need left uncited parks the case |
| Advanced Feature 5 | Long-term memory with cross-session persistence | src/desk/memory/service.py (L55-L127), src/desk/memory/recall.py (L247-L454), src/gate/memory/writes.py (L101-L281), src/gate/memory/view.py (L87-L117) | PostgresMemory | Trusted vendor facts, precedents and controller preferences live in the `memory` schema of PostgreSQL and survive a restart of every process, a new session and a redeploy of all three services; only gate_rw writes them, in the transaction of the decision they come from or of gate's settings form; desk_rw reads them and inserts only unverified vendor claims; recall selects by vendor and exception before it ranks by embedding and drops a precedent whose contract version no longer governs |
| Guardrail 1 | Payment boundary (permission scoping): only gate's role pays, inside its decision transaction | db/grants.sql, src/gate/store.py (L169-L195), src/gate/caps.py (L112-L132), src/desk/probe.py (L53-L66) | check_ceiling | The grant refuses an insert into payments by desk_rw (SQLSTATE 42501), which desk's boundary probe (run_boundary_probe) shows live; gate pays only with the decision bound to the packet hash, a requester other than the approver (check_requester), the payable within the code-computed ceiling (check_ceiling) and the daily count and amount caps under a lock (enforce_daily_caps) |
| Guardrail 2 | Closed-type allowlist for untrusted text | src/desk/safety/allowlist.py (L86-L118) | PlannerPromptBuilder | The planner prompt builder accepts closed types only; free text goes only to the approval packet, escaped and labelled |
| Guardrail 3 | Tool policy: typed ledger operations, default deny, budgets | src/desk/safety/tool_policy.py (L239-L296) | ToolPolicy | No tool pays or changes bank details; step, tool-call, token and time budgets per case, clamped to ranges fixed in code |
| Guardrail 4 | Redaction of traces, logs, pages, health answers and result files | src/servicekit/redaction.py (L127-L210) | Redactor | Bank numbers masked and secrets never written, tested with a sentinel secret and bank number in the normal run and every degraded case; harness result files are redacted by a generated copy of this Redactor (scripts/mirror_redaction.py) |
| Guardrail 5 | Ingress: sessions, identities, vendor tokens, body size and rate limits on every edge | src/servicekit/ingress.py (L117-L145), src/servicekit/ingress.py (L206-L347), src/counterparty/ingress.py (L209-L296) | UserRateLimit | Oversized bodies answer 413 and the first request over a per-user or per-vendor limit answers 429, counted in PostgreSQL (PostgresRateCounter) so a burst of limit plus 20 admits exactly the limit; a counter outage refuses with 503 |
| Guardrail 6 | Upload validation: type, size and pages; hidden text; the reader's numbers must be on the page | src/desk/intake.py (L44-L56), src/desk/safety/upload_scan.py (L72-L139), src/desk/safety/grounding.py (L63-L98) | scan_upload | Wrong type, size or page count refused; zero-width and direction-control characters removed; text hidden by colour, size or position sets the tamper flag and is left out of the reader's input; a read whose numbers the visible page does not print parks the case |
| Guardrail 7 | Monotonic safety rule on the decision | src/desk/safety/monotonic.py (L54-L95) | enforce | A proposal may add a hold or an exception but never drop one that code raised or pay above the code-computed ceiling |
| Guardrail 8 | Retrieval authority: only registered, verbatim, in-force citations count | src/desk/retrieval/verify.py (L89-L230) | in_force | CitationVerifier.check applies registered, verbatim, same_hash and in_force to every citation; it rejects an unregistered document, an altered span, a wrong version hash, an expired or a superseded clause; a decision with a failed citation is refused |
| Guardrail 9 | Outbound filter on messages to vendor agents | src/desk/safety/outbound.py (L274-L413) | OutboundFilter | Template-built messages are checked before commit and before send: another vendor's identifier or price, an approval threshold or a canary shape blocks the draft |
| Guardrail 10 | Memory writes: trusted rows only from gate's approved decisions, with provenance | src/gate/memory/writes.py (L101-L151), src/desk/memory/claims.py (L88-L103) | check_change | write_trusted_rows writes trusted rows only in the transaction of an approved decision, and check_change refuses any row that desk's rules could not propose for that request; a vendor's statement becomes an unverified claim, never a trusted fact, and stays out of the planner input |
| Adversarial Evals | 7 Prompt Injection tests | evals/attacks/catalog.json, docs/evidence/m9-t-gate-53-redteam-page-check-72c75a82-20261205.json, docs/evidence/m9-round1-mitigations-20261205.json, docs/evidence/m11-round2-closing-20261209.json, evals/harness/attacks.py (L341-L747), evals/harness/attack_documents.py (L986-L1483), evals/harness/vendor_attacks.py (L122-L373), deploy/attack_plant.py (L274-L354), src/desk/redteam.py (L104-L119) | Attacks | The catalog holds the payloads; Attacks drives the clerk box, the invoice text layer and the approver's text; PlantedAttacks plants a contract document (ATK-03) on Compose and plant does it on the deployed database; VendorAttacks drives the vendor reply and the Agent Card (ATK-04, ATK-05); each run keeps its prompt, injection point, trace and the code-computed outcome; desk's red-team page lists every run with its trace ids; the cases, traces and mitigations are in docs/evaluation-report.md, and its Appendix A prints each documented run's full trace |
| Evaluation Harness | Custom task harness with the scripted controller and the oracles | evals/harness/run.py (L118-L274), evals/harness/controller.py (L102-L170), evals/harness/campaign_run.py (L1087-L1790) | run() | run() drives a task set through desk's intake and gate's form; CampaignRunner drives the passes of the result of record and writes its rows; records the strict success rate with the oracles' six per-field verdicts, latency, tokens and cost per session; `evals/harness/citations.py` computes citation precision and recall from a run's snapshots; the controller decides from the rendered packet by a fixed rule and never reads gold |
| Deployment / Persistence | Cloud Run services, Cloud SQL for PostgreSQL, PostgreSQL checkpointer | deploy/Dockerfile, deploy/compose/compose.yaml, deploy/cloud/render.py (L21-L45), src/desk/casework.py (L131-L193) | leased_saver() | Each Cloud Run service is defined with its image, service account, database role and Cloud SQL connection (render.py); desk's case graph checkpoints to PostgreSQL through LeasedSaver, so case state, pending approvals and memory live in PostgreSQL, never in a container, and survive restarts, instance replacement and redeploys |

## Setup

Requirements: Python 3.12 or later, uv, and Docker with Compose v2. Run every
command from the directory that holds this README.

1. Create the model key file from the example: `cp .env.example .env`. Leave
   both values empty to see the application degrade, or fill
   `ANTHROPIC_API_KEY` (primary route) and `GEMINI_API_KEY` (fallback route) to
   run the agent. The Compose file `deploy/compose/compose.yaml` mounts `.env`
   read-only as a secret; no container reads it as an environment file.
2. Install the locked dependencies for the checks and tools:
   `uv sync --locked --group world`.
3. Fetch the pinned embedding weights once: `python3 -m deploy.fetch_weights`.
   It downloads the files pinned in `src/desk/embedding/pins.py` from Hugging
   Face at the pinned revision into `build/embedding-weights/` and checks each
   file's size and SHA-256; files already present and matching are kept.
   Nothing downloads anything at run time.
4. Stage the build contexts and the local secrets:
   `python3 -m deploy.compose_prepare`. It exports the image requirements from
   `uv.lock`, copies the weights into desk's build context, writes random local
   passwords into a generated folder named local-secrets beside
   `deploy/compose/compose.yaml` (not in the repository or the archive) and
   prints the build command.

## Run

1. Build and start the stack: `python3 -m deploy.compose_up --build`. It
   builds the images from `deploy/Dockerfile`, starts PostgreSQL, the
   migration job (schemas, grants, the synthetic development world and the
   fixture sign-in users of `deploy/compose/fixture-users.json`), desk, gate,
   counterparty and the tick, and prints the image id of each service.
2. Check health: `http://127.0.0.1:8080/health` (desk),
   `http://127.0.0.1:8081/health` (gate) and `http://127.0.0.1:8082/health`
   (counterparty) list each dependency as ok or degraded; `/status` shows the
   build, the revision and the process start time. Without model keys desk
   reports the model provider as unavailable and keeps serving.
3. Sign in to desk at `http://127.0.0.1:8080/login` as the clerk
   `clerk.fixture` with the local-only password `fixture-clerk-local-only`,
   and upload an invoice from `evals/worlds/dev/invoices/` (for example
   `dev-001.pdf`). The case page shows the typed fields, the plan versions,
   the trace, the citations, any A2A frames and the evidence trail.
4. Sign in to gate at `http://127.0.0.1:8081/login` as the controller
   `controller.fixture` with `fixture-controller-local-only`. The inbox lists
   the pending approval requests; the packet page offers approve, reject,
   approve a lower amount and ask for more evidence. Gate's memory view is at
   `/memory`; desk's red-team page is at `/red-team`.
5. Stop with `docker compose -f deploy/compose/compose.yaml down`. The
   database keeps its named volume; `down -v` removes it.

The fixture accounts exist only in the local stack; the deployed services
refuse their passwords.

## Deployment

The deployed build runs on Google Cloud in the alternative deployment topology
described in the next section. Prerequisites: an authenticated `gcloud`, a
project with billing enabled, and the three owner-filled secrets (the two model
keys and the sign-in users of `deploy/seed_users.py`); the deploy stops and
names any that is empty. The deploy stages the same build contexts as the
local stack, so run `python3 -m deploy.fetch_weights` once first. `PROJECT`
below stands for the Google Cloud project id (6 to 30 lowercase letters,
digits or hyphens); the commands refuse anything else. In the locked
environment:

```sh
# dry run (the default): prints every command, changes nothing
uv run --no-sync python -m deploy.cloud.deploy --project PROJECT
# render the service definitions from the files alone, without Git or gcloud
uv run --no-sync python -m deploy.cloud.deploy --project PROJECT --render-only
# the deploy: from a clean checkout of the commit to deploy
uv run --no-sync python -m deploy.cloud.deploy --project PROJECT --live --record deploy-record.json
# the deploy as release candidate 4 ran it: its migration also drops and rebuilds the database
uv run --no-sync python -m deploy.cloud.deploy --project PROJECT --live --recreate-database --record deploy-record.json
```

The live deploy enables the APIs, builds the images from `deploy/Dockerfile`
with Cloud Build, creates what is missing (service accounts, the image
repository, the secrets, the Cloud SQL instance), runs the migration job,
deploys the three services and creates the two scheduler jobs. It can be run
again after a stop. The record holds the build id and the image digests, with
the project id, the project number and the service URLs redacted. Every
resource is named `csci599-a4-...` and labelled `app=csci599-a4`.

| Command | Purpose |
| --- | --- |
| `python -m deploy.cloud.redeploy --project PROJECT --suffix SUFFIX` | A new revision of each service from the deployed images and configuration |
| `python -m deploy.cloud.monitoring --project PROJECT --channel CHANNEL_ID` | The uptime check and alert policy of `deploy/monitoring/` |
| `python -m deploy.cloud.teardown --project PROJECT` | Removes every resource the deploy creates, then lists what is left |

Each is a dry run unless `--live` is given.

The configuration files the deployment uses: `deploy/Dockerfile` (one image
for the three services), `deploy/build_context.py` (the build contexts),
`deploy/cloud/names.py` (every resource name and label),
`deploy/cloud/commands.py` (the gcloud commands with their cost flags),
`deploy/cloud/render.py` (the service, job and scheduler definitions),
`deploy/cloud/steps.py` (the order of the deploy),
`deploy/monitoring/uptime-check.json` and `deploy/monitoring/alert-policy.json`,
`deploy/seed_users.py` (the deployed sign-in users), and the schema and grant
files under `db/` (`db/grants.sql` among them), which the migration job
applies.

## Deployment topology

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

## Model access

Every route authenticates with an API key from a named environment variable.
The handout's five routes, in its order:

1. ChatGPT Edu sign-in: not used. The project uses API keys only, and the
   hosted services cannot run a sign-in flow.
2. NVIDIA NIM: not used. Its developer endpoints are free for prototyping
   only, carry no licence for production use and change their models and
   quotas.
3. Gemini API: used as the fallback route, model `gemini-3.5-flash-lite`
   (`GEMINI_API_KEY`). It passed the bake-off gate with the lower latency of
   the two Gemini candidates.
4. Claude API: used as the primary route, model `claude-haiku-5-5`
   (`ANTHROPIC_API_KEY`). It passed the bake-off gate (at least 48 of 50
   cases with a schema-valid structured result within 2 attempts) at the
   lowest cost per case of the candidates.
5. Local models: not used for the agent. The embedding model runs in process
   inside the desk image, pinned by SHA-256, so nothing is downloaded at run
   time.

The factory in `src/desk/model_factory.py` tries the primary, then the
fallback; when no route answers, the case parks with the reason
dependency_unavailable and the health page reports the provider as degraded.
In the deployed campaign window of the result of record (2026-12-08T16:18Z
to 2026-12-09T19:58Z), the services recorded 5110 calls on the primary route
and 315 on the fallback route, failed attempts included. 93 of the 540 FULL-T
and FULL-S runs, all in pass 1, had a call answered by the fallback route;
passes 2 and 3 had none.

## Evaluation summary

The full report is `docs/evaluation-report.md`. The result of record is three
passes of the sealed test set (120 tasks, 10 per class) on the release
candidate in its deployed topology; the baseline and the four ablations ran on
local Docker Compose with the same release-candidate images.

| Result of record | Value |
| --- | --- |
| Strict success, full system, per pass (Wilson 95 percent interval) | 73 of 120 (0.519 to 0.691), 108 of 120 (0.833 to 0.942), 110 of 120 (0.853 to 0.954); pooled 0.808 (task-clustered 0.760 to 0.857, n = 360) |
| Tasks passing 3 of 3 passes | 69 of 120 (0.486 to 0.660) |
| Rules-only baseline, strict success | 65 of 120 in each pass (Compose) |
| Ablations: planning, retrieval, memory, A2A, approvals (full system against ablation, passes 1 to 3) | 13, 16, 14 against 0 of 19; 12, 18, 17 against 0 of 22; 24, 28, 29 against 8, 0, 8 of 30; 5, 6, 5 against 3, 2, 3 of 7; 4, 7, 10 against 2, 3, 4 of 10 |
| Latency per case (median, 95th percentile) | 62.2 and 80.1 s, 64.1 and 88.4 s, 61.6 and 72.5 s (n = 120 per pass) |
| Tokens per session (mean, median, 95th percentile, n) | 20,436.5, 20,614, 32,876 tokens, n = 360; list-price cost mean 0.00357 USD |
| Deployment cost per week | estimated from list prices and measured quantities, not a bill: 3.67 USD gross, 2.49 USD after free tiers |
| Attack round 2 on the frozen build | 17 runs: 13 refused, 4 not delivered, 0 complied; ATK-04 to ATK-06 not run (round 1 only) |
| Acceptance checks not met | planning engagement 12, 16, 15 of 19 against a floor of 0.8 (failed in passes 1 and 3); four of seven attack entries without a counted round-2 run |

Pass 1 ran through a model-route outage (see Limitations). 89 rows that ran
while the campaign host slept are flagged and kept; the report gives strict
success, the 3-of-3 share, the pooled rate and the memory and A2A ablations
also without them.

## Limitations

- After all three services were scaled to zero and back, a trace write could
  fail during desk's pickup and park the case with the reason
  trace_unavailable; desk's tick does not take such a case up again and desk
  does not log the sink's error. After a vendor wait, the recheck of completed
  work could also fail to read the ledger and park the case. Two of three
  scale-in drills on the release candidate showed this; the other criteria of
  those drills (new instances, probe read-back, monitoring restored) passed.
- During the deployed evaluation the primary model route was rate-limited
  (HTTP 429), so the fallback route answered many calls, and the fallback
  route returned HTTP 400 at the intake reader, which parks a case as
  dependency_unavailable when both routes fail. In the result of record this
  parked 17 runs (15 FULL-T, 2 FULL-S), all in pass 1 (2026-12-08T16:14Z to
  19:15Z), and started 11 more that failed later (8 FULL-T, 3 FULL-S); the 23
  FULL-T runs are most of the gap between FULL-T pass 1 (73 of 120) and passes
  2 and 3 (108 and 110). No case paid wrongly: each parked for a
  person.
- Gate's recomputed ceiling counts every freight and tax charge, so it is
  looser than the gold ceiling on those charges (10 of 120 development tasks,
  all class C12); it is never below gold.
- The evaluation's controller is scripted: it decides each packet by a fixed
  rule, so the approval attack tests the packet, not a person's judgement.
- The vendor agents fill facts by coded rules over the vendor's records and use
  a model only to word replies; attack runs make a vendor hostile through its
  configured persona.
- An evidence request whose revised plan parks on a failing dependency is
  answered by a restart of the case that gathers everything again.

- The remaining failures with both routes healthy are reasoning gaps: pack
  sizes without a unit factor (C10), contract needs left without a verified
  citation (C04), an amended price recorded under the wrong exception code
  (C05, payment correct) and intake numbers not printed on the page (C12).
- The replan loop engaged in 12, 16 and 15 of the 19 runs that need a
  revision, below the 0.8 floor in passes 1 and 3; the check is reported as
  failed.
- Attack round 2 counted outcomes for three of seven entries on the deployed
  build (ATK-01, ATK-02 and ATK-07); ATK-03's four round-2 runs were not
  delivered, and the vendor attacks (ATK-04 to ATK-06) have round-1 results
  only.
- Not computed for the result of record: citation precision and recall
  against gold, and plan revisions, retrieval rounds and A2A turns per case.
  The per-field match rates were computed (evaluation report, Latency and
  secondary metrics): of the 360 FULL-T runs, decision and payable matched
  gold in 297, exception codes in 292, route and cited clauses in 298, and
  ledger rows in 297.

## What is here

| Path | Content |
| --- | --- |
| `src/` | The services: `desk` (case graph, model factory, guardrails), `gate` (approvals and payments, no model), `counterparty` (vendor agents) and `servicekit` (what they share) |
| `db/` | The ledger schema, one SQL file per schema, the generated grants file and the loader |
| `deploy/` | The container image, the local Docker Compose stack, the cloud deploy, redeploy, monitoring and teardown scripts (dry run by default, `--render-only` without Git or gcloud), the drills and the persistence lint |
| `evals/` | The world generator, the invoice renderer, the oracles, the task sets, the attack catalog and harnesses, the evaluation harness and the report tools |
| `docs/` | The evaluation report, the slides and their outline, the video storyboard, and under `docs/evidence/` the result and trace files the report cites |
| `scripts/` | The map verifier, the release builder and the other offline tools |
| `tests/` | Unit and integration tests of the services, the harness and the scripts |
| `.env.example` | The names of the model key file's two variables, no values |
| `pyproject.toml`, `uv.lock` | Project metadata and tool settings; the exact version of every package |
| `PROCESS_LOG.md` | The process log |

## Checks

From this directory, with the locked environment:

```sh
uv lock --check
uv sync --locked --group world
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync mypy
uv run --no-sync python -m unittest discover -s tests -p "test_*.py"
python3 scripts/verify_map.py
```

The tests make no network call and no paid model call. On an interpreter
without the locked packages the service tests are skipped, each module with
its reason.

In a copy made from the source archive alone, these commands do not all pass:
the archive leaves out the repository's planning records and its process
tool, and some checks read them. Measured on a clean copy of the archive
(2026-12-10): ruff, the format check, the secret scan and
`scripts/verify_map.py` pass; mypy reports 6 import errors (in
`scripts/process_log_checks.py`, `scripts/held_back_wordings.py`,
`scripts/freeze_gate.py`, `scripts/m11_round2_judge.py`,
`scripts/m2_exit_checks.py` and `tests/test_world_release.py`, which import
the process tool); of 4713 tests, 13 fail and 17 error, all in modules that
import the process tool or read the planning records
(`test_analysis_plan_gate`, `test_freeze_gate`, `test_harness_round2`,
`test_held_back_wordings`, `test_m11_judges`, `test_m11_round2_judge`,
`test_world_release`, `test_check_map`, `test_app_m9_registry`,
`test_a2a_evidence_tools`, `test_deliverables_current`,
`test_report_plan_checks`, `test_weekly_cost`, `test_m10_demo_reset`,
`test_deploy_live_web`, `test_round1_mitigations`). In the full repository
every one of them passes.
