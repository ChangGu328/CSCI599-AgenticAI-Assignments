# Design Gate Addendum: Samples of ADR 0005, Complexity Floor, Shared Axes

- Recorded at (UTC): 2026-11-20T00:10:54Z
- Milestone: M0, for check T-OBJ-01 of the test plan.
- Adds to `m0-design-gate-20261119.md` and its JSON record, which stay
  unchanged. Sources: that record, `m0-assignment3-design-facts-20261119.json`
  (facts E3-01 to E3-79), the implementation plan as of commit `2ce8ca3` and
  later, ADR 0005, ADR 0017 and ADR 0019. Nothing here has been built.

## 1. The four samples that ADR 0005 names

| Sample named in ADR 0005 | Where the record lists it | Closeness | Structural difference stated in the record |
| --- | --- | --- | --- |
| LangGraph plan-and-execute notebook | Planning: [LangGraph Plan-and-Execute tutorial](https://github.com/langchain-ai/langgraph/blob/23961cff61a42b52525f3b20b4094d8d2fba1744/docs/docs/tutorials/plan-and-execute/plan-and-execute.ipynb) | very close | Typed steps from a closed vocabulary run by a deterministic dispatcher; postconditions from a catalogue checked in code; replan only on a recorded mismatch; a separate verify node before decide; versioned plans; escalation instead of a forced answer |
| LangGraph retrieval notebooks | Retrieval: [Build a custom RAG agent with LangGraph](https://docs.langchain.com/oss/python/langgraph/agentic-rag) and [the Self-RAG, CRAG and Adaptive RAG notebooks](https://github.com/langchain-ai/langgraph/tree/main/examples/rag) | close | Typed evidence needs and a gap list computed by code; coverage only through the citation verifier (span, version hash, in force on the invoice date); second rounds through registry pointers; no relevance grader |
| A2A purchasing-concierge codelab | A2A and the application domain: [Purchasing Concierge and Remote Seller Agent](https://codelabs.developers.google.com/intro-a2a-purchasing-concierge) | very close (A2A), related (domain) | The contact is a typed plan step with the vendor chosen by code; answers to input-required are built by code from the ledger; write-before-send with message-id deduplication; per-vendor tokens bound to the call context; no A2A party can pay |
| A2A expense sample | A2A: [ADK expense reimbursement agent](https://github.com/a2aproject/a2a-samples/tree/main/samples/python/agents/adk_expense_reimbursement) (close) and the application domain (related) | close | The approval and the payment live in a second service with no model and commit in one transaction; the form is rendered from the ledger, bound to a packet hash, and approved by a controller who is not the requester |

## 2. The complexity floor (requirement OBJ-07)

The four measures of ADR 0017, item 8c, which check T-OBJ-03 compares on the
frozen build. Assignment 3 values come from its own records; Assignment 4
values are planned, under the option the owner chooses in ADR 0019.

| Measure | Assignment 3 (facts) | Assignment 4, planned (option A or B) | Planned source |
| --- | --- | --- | --- |
| Deployed services with their own identity | 1: one Cloud Run instance running seven processes in one container (E3-69, E3-70, E3-71) | 3: desk, gate and counterparty, each a Cloud Run service with its own service account and database role | Plan Sections 5 and 9; ADR 0005; ADR 0014 |
| Agents with their own model loop | 1: the Hermes gateway and its model (E3-72); the routing proxy has none (E3-74) | 2 with A2A (desk and the vendor agents of counterparty), 1 if A2A is cut (desk), which equals the Assignment 3 value | Plan Sections 4.5 and 5; ADR 0004 cut order |
| Guardrail layers with a test that fails when the guard is removed | 3 (the complexity measures of the facts file) | 10: the layers of the guardrail table of plan Section 6, each with a removal test | Plan Section 6; ADR 0008 |
| Distinct tasks in the evaluation result of record | 123: 26 grader tasks and a sealed suite of 97 (E3-76, E3-78) | 150: 120 sealed tasks and 30 sealed two-session sequences, three passes each | Plan Section 7; ADR 0017, item 13 |

The count of claimed features is not compared: the two handouts' menus
differ, and Assignment 3 claimed six features from its own menu (E3-66). If
the owner chooses option C of ADR 0019, the fallback application, these
values are planned again for it.

## 3. The axes shared with Assignment 3 and the lesson behind each

The axes table of the record marks five axes on which Assignment 4 does not
differ from Assignment 3. The handout lets lessons carry over and caps only an
extension, rebadge or continuation of the assistant as an application. For
each shared axis, the lesson this design carries and what it changes:

| Shared axis | Lesson carried from Assignment 3 | What changes here |
| --- | --- | --- |
| Cloud provider and compute product (Cloud Run) | Deployment discipline: a revision identified by build, health endpoints, logging and an uptime check (E3-69) | Three ordinary services with separate identities instead of one instance; state in Cloud SQL instead of a Cloud Storage snapshot (E3-15, E3-17) |
| Human approval before a consequential action | Keep the effect away from the model and bind the approval to the content (E3-01 to E3-06) | The decision is a durable row in the same transaction as the payment and an outbox row, enforced by database grants in a separate service; Assignment 3 kept approvals in process memory and lost them on restart (E3-06) |
| Long-term memory | Memory must survive a redeploy and untrusted text must not become memory (E3-15, E3-25, E3-26) | Typed relational records written only by gate from a controller's decision or a ledger event; in Assignment 3 the model wrote free-text entries with a tool (E3-14, E3-18) |
| Scheduled or background work | Scheduled work runs without a model reading untrusted input (E3-55, E3-73) | A stateless scheduler tick that only resends undelivered resumes and advances open vendor tasks by stored identifiers |
| Development process and tooling | Requirement traceability, decision records and an append-only ledger | The tooling was written new for Assignment 4 (ADR 0002), and the process files are not in the submission archive (ADR 0016, accepted by ADR 0018) |
