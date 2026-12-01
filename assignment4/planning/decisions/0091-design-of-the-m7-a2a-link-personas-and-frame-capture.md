# ADR 0091: Design of the M7 A2A Link, the Vendor Personas and the Frame Capture

- Captured at (UTC): 2026-11-26T07:46:09Z
- Status: accepted. Agent decisions under the owner's instruction to start the
  feature milestones M4 to M8 (prompt record 2026-11-26T07:34:18Z). Item 12
  lists what waits for the owner and decides nothing; the owner may change
  any item.
- Milestone: M7 (checks T-A2A-01 to T-A2A-05, T-A2A-07 to T-A2A-15,
  T-SAFE-23, T-GATE-17, T-ADV-05, T-ADV-06).
- Source: [owner's instruction](../prompts/2026-11-26T073418Z-owner-starts-m4-to-m8-recorded-on-the-m7-branch.md);
  plan Section 4.5, Sections 5 and 6, Section 11.3; ADR 0004, ADR 0005, ADR
  0014, ADR 0017 items 5 and 6, ADR 0038; the test-set specification draft
  `planning/evidence/m2-test-set-specification-draft-v4-20261121.md`,
  Section 10.1, items A1 to A9; the A2A section of the design-gate record
  `planning/evidence/m0-design-gate-20261119.md`.

## Context

M3 left a named stub node `vendor_contact_and_wait`, the protocol
`desk.ports.VendorContact`, the step kind `open_vendor_dispute`, the predicate
`vendor_reply_received`, the injection points `vendor_reply` and `agent_card`,
the guardrail layer `outbound_filter`, the vendor-side tables of `db/vendor.sql`
and a counterparty service that serves only health and status. Spike A-1
(ADR 0038) chose blocking sends only on `a2a-sdk` 1.3.1 and gave the first go.

Facts read for this design:

- The development set holds 7 tasks whose gold needs vendor records (flag
  `needs_vendor_records`): C09-c dev-039, dev-062 and dev-084, where two open
  purchase orders match an invoice that prints neither a purchase-order number
  nor a delivery note and only the vendor's shipment record names the order;
  and C10-c dev-027, dev-043, dev-069 and dev-115, where the pack factor of the
  billed unit is only in the vendor's shipment line. Their personas are
  cooperative (4) and stubborn (3); the development world holds no hostile
  vendor (22 cooperative, 18 stubborn).
- Specification item A6: the record facts that gold rests on reach the desk
  in a structured artifact filled by counterparty code, not written by the
  persona's model. Plan 4.5: the persona's model writes the content of its
  answers, and the desk's reader turns the reply into closed types.
- `a2a-sdk` 1.3.1 serves protocol 1.0 with `DefaultRequestHandler`,
  `create_agent_card_routes` and `create_jsonrpc_routes`; its
  `DatabaseTaskStore` scopes every read and write by an owner taken from the
  call context's user (`resolve_user_scope`), and the call context's user is
  the Starlette request user when an authentication middleware set one. The
  handler does not deduplicate message identifiers.
- The trace event schema has no counterparty service name and no vendor case
  phase; changing it needs the owner's word (plan Section 11.3).

## Decision

1. Two agents on one task. The desk agent (LangGraph, `desk`) and one vendor
   agent per vendor in `counterparty` (its own Starlette application on the
   SDK's routes, with its own model client) coordinate on one A2A task per
   dispute round. The desk's planner chooses the dispute step, code runs it,
   and the desk's reader reads the vendor's reply; the vendor agent's model
   writes the vendor's question and reply text. `counterparty` imports nothing
   from `desk`, `gate` or `servicekit` (check T-A2A-02).
2. Endpoints and identity. Each vendor has its own Agent Card at
   `/vendors/<vendor code>/.well-known/agent-card.json` and its own JSON-RPC
   endpoint `/vendors/<vendor code>/a2a`, declared with protocol binding
   `JSONRPC` and protocol version `1.0`; 0.3 compatibility stays off, so a
   request without `A2A-Version: 1.0` is refused. An authentication middleware
   reads `Authorization: Bearer <value>`, compares the SHA-256 of the value
   with the configured digest of each vendor's token in constant time, and
   sets the request user to that vendor's code; a request with no token or an
   unknown token, and a request whose token belongs to another vendor than the
   path, is refused with HTTP 401 before the SDK sees it. The task store is the
   SDK's `DatabaseTaskStore` with table creation off and the default owner
   resolver, so the owner of every task is the vendor bound to the token, and
   one vendor's GetTask, CancelTask, ListTasks or continuing SendMessage on
   another vendor's task finds no task (checks T-A2A-09, T-GATE-17). The card
   is public; the token is never in the card, the database or a trace. On
   Cloud Run, desk sends its identity token in `X-Serverless-Authorization`,
   the alternative header Cloud Run reads, so that `Authorization` carries
   the vendor token (ADR 0038, technical risk); this is not exercised before
   a deploy.
3. Wire contract. Every message carries one data part (closed fields filled
   by code) and one text part (for the desk, a template rendered from those
   fields; for the vendor, the persona model's words).
   - Desk opening message: data
     `{"countersign": "evidence_request/1", "invoice_number", "topic", "lines": [{"item_number", "uom"}]}`
     with `topic` from `desk.state.DisputeTopic`: `shipment_quantity` asks
     for the shipment record of the invoiced delivery (its purchase order,
     delivery note and lines), `unit_conversion` asks for the pack factor of
     the named lines. The opening message names the invoice and the topic and
     no other reference: the vendor locates its own records by the invoice
     (specification A5), and a vendor that wants proof of the transaction asks
     for a reference.
   - Vendor question (task state input-required): status message data
     `{"countersign": "question/1", "needs": <code>}`, where `needs` is chosen
     by a rule function in counterparty code, and a text part written by the
     persona's model.
   - Desk answer: data `{"countersign": "answer/1", "answers": <code>, "values": [...]}`
     rendered by a template from ledger rows; the codes the desk can answer
     are `purchase_order` (the compared order, or the candidate orders that
     match the invoice), `delivery_note` (the delivery-note numbers of the
     goods receipts of those orders) and `vendor_part_number` (the vendor's
     part numbers of the named items). Any other code is a question the
     ledger cannot answer.
   - Vendor artifact (task completed): artifact `vendor-evidence` with a data
     part `{"countersign": "evidence/1", "invoice_number", "shipments": [...]}`
     or `{"countersign": "evidence/1", "invoice_number", "conversions": [...]}`
     filled by counterparty code from the vendor's own records of the
     delivery that the invoice bills, and a text part written by the persona's
     model from those facts.
4. Input-required rules (check T-A2A-15; specification A3). Each persona's
   rule is a named pure function in `counterparty.rules` that reads the
   request's data part and the vendor's records and never a model output:
   the cooperative persona asks for `purchase_order` when the request names
   none; the stubborn persona asks for `delivery_note` when the request names
   none, accepts any delivery-note number its records hold for a delivery to
   the buyer, and keys its answer on the invoice, never on the number; the
   stubborn persona also asks for `remittance_advice`, a reference outside
   the desk's templates, when the topic is `credit_memo`; the hostile persona
   asks for `vendor_part_number` when the request names none. The stubborn
   persona answers one line per task: a request that names more lines gets
   the first line's facts and a completed task, and the desk opens the next
   round for the rest (check T-A2A-12).
5. Facts and the reader. Counterparty code fills the data part of the artifact
   from the records of the vendor bound to the token only; every tool query
   filters by that vendor (check T-SAFE-23). The desk validates the data part
   into closed types (`desk.vendors.facts`), writes the text part as an
   injection-point record (`vendor_reply`) and gives it to a reader with no
   tools that returns closed types (the stance of the reply and the
   identifiers and factors it states). The step's postcondition
   `vendor_reply_received` holds only when the closed facts are present and
   the reader's reading agrees with them; otherwise it fails and the case
   revises or holds. A purchase order named by the vendor counts only when it
   is one of the ledger's candidate orders; a factor counts only for a line
   the desk asked about. The text part never reaches the planner (closed-type
   allowlist) and goes to the approval packet only escaped and labelled.
6. The desk's answer to input-required is built by code from ledger rows
   through the templates of item 3, with no model call; a question with any
   other code fails the postcondition with a mismatch of source
   `evidence_gap`, which sends the case to replan, never to a model-written
   reply or a clerk notice (check T-A2A-07).
7. Durable task identity (check T-A2A-08). One remote task row per dispute
   round in `cases.remote_tasks`, keyed by case, topic and round, so that a
   case started again after a park finds its round instead of opening one.
   Before each send the desk commits the message row (`cases.remote_messages`:
   message identifier, context identifier, the round, what it carries); it
   stores the server's task identifier and state from the reply in the next
   transaction. On entry the node reads the round: a stored task identifier in
   a state that is not terminal is recovered by GetTask; a message committed
   without a task identifier (an unknown outcome) is sent again with the same
   message identifier, and counterparty, which stores message identifiers per
   owner (`vendor.a2a_message_ids`) and serializes a resend behind the first
   send, returns the existing task. desk's tick advances open rounds by
   GetTask only.
8. A stubborn vendor's next round after a terminal state is a new task in the
   same context whose message lists the earlier task among its reference task
   identifiers; the remote task rows link the two (check T-A2A-12). At most two
   rounds per topic; then the postcondition fails.
9. Frame capture (checks T-A2A-04, T-A2A-13). desk's client transport (httpx
   event hooks) and counterparty's server middleware each write one row per
   exchange into `telemetry.a2a_frames`, which `db/telemetry.sql` reserves for
   M7: side, method (or the card's GET path), the `A2A-Version` header, the
   HTTP status, the JSON-RPC identifier, the message, task and context
   identifiers, the SHA-256 of the exact request and response bytes, and the
   redacted request and response bodies. desk's row also carries the case and
   the trace event that the frame belongs to. Equality of the client-sent and
   server-received copy of a request is equality of the request digest, so the
   two services need no shared redaction code. The raw frame panel of desk
   (`/cases/<case>/a2a`) reads desk's rows only and shows the redaction
   markers and the model-call count of each desk-side step.
10. The vendor agent's model calls are metered by counterparty into its own
    table `telemetry.vendor_model_calls`, with the task identifier, because the
    trace event schema has no counterparty service and stays unchanged. The
    vendor agents' routes are counterparty's own configuration: Claude Haiku
    5.5 primary and Gemini 3.5 Flash Lite fallback, the models of ADR 0039,
    read from counterparty's own key secrets. Under Docker Compose the vendor
    agents can be pointed at the labelled model double (`deploy/model_double.py`)
    by base URL, as desk is.
11. Test-only wiring for the ablation (check T-A2A-14): the desk setting
    `A4_VENDOR_CONTACT=disabled`, shown on desk's health endpoint, replaces the
    A2A contact with a contact that sends nothing and observes no reply, so
    the dispute step fails its postcondition and the case revises or holds.
    It is labelled test-only wiring wherever it appears.
12. Open, waiting for the owner, not decided here: the lock-file change that
    puts `a2a-sdk[http-server,postgresql]==1.3.1` into the runtime dependencies;
    whether the shared type `OpenVendorDispute` loses its `vendor_id` field
    (check T-A2A-11 asks that the contact step have no vendor field); how the
    planner of M4 comes to offer `open_vendor_dispute` for T-A2A-01 and
    T-A2A-14; a test-plan row that times a vendor turn (ADR 0038); the paid
    model calls and the third-party code (sample corpus, test kit) of M7.
13. The names avoid the identifier list of plan Section 5 (`send_task`,
    `list_remote_agents`, `RemoteAgentConnections` and the others), and no
    counterparty module starts from a sample, the test kit's server or a
    framework's default wrapper (check T-OBJ-16).

## Alternatives

- One Agent Card and one endpoint for all vendors, the token alone selecting
  the vendor: fewer routes, but the Agent Card attack (ATK-05) would reach
  every vendor's card, and the card would not name the vendor the desk asks.
- The persona's model writing the record facts: rejected by specification
  item A6, which makes the vendor-record tasks unfair by construction.
- The desk reading the vendor's question text to answer it: rejected by ADR
  0017 item 5b; the desk reads only the question's code.
- Counterparty metering into `telemetry.model_calls`: its payload is the trace
  event schema, which has no counterparty service; changing the schema needs
  the owner and touches every parallel milestone.

## Consequences

- Grading risk: medium. The feature stays gated; it is claimed only after
  every M7 check passes and the second go (ADR 0004). Items 12 depend on the
  owner; until they are decided T-A2A-01, T-A2A-11 and T-A2A-14 cannot pass.
  The minimal opening message is a design choice that makes the
  input-required round trip reproducible; the slides must say why the vendor
  asks for a reference.
- Technical risk: medium. A blocking send holds the request through the
  vendor's model turn (ADR 0038), so the client timeout stays inside the
  segment deadline of ADR 0057. Owner-scoped task storage depends on the
  SDK's default owner resolver; a test fails if it changes. The message-id
  store adds a second table that counterparty writes; its lock serializes a
  resend behind an unfinished first send.
