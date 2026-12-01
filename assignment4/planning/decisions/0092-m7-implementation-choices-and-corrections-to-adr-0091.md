# ADR 0092: M7 Implementation Choices and Corrections to ADR 0091

- Captured at (UTC): 2026-11-26T08:46:22Z
- Status: accepted. Agent decisions under the owner's instruction to start the
  feature milestones M4 to M8 (prompt record 2026-11-26T07:34:18Z). Item 9
  lists what still waits for the owner and decides nothing; the owner may
  change any item.
- Milestone: M7.
- Source: [owner's instruction](../prompts/2026-11-26T073418Z-owner-starts-m4-to-m8-recorded-on-the-m7-branch.md);
  ADR 0091; the commits of the branch `a4/m7-a2a` from `380c464b` to
  `d5ee4c7b`; the coordination notes of the parallel sessions (outside the
  repository); test-plan rule 7.

## Context

ADR 0091 fixed the design before code. Building it showed four places where
its wording does not match what the code does, and needed choices that ADR
0091 did not make. This record states both, so that the records match the
code. ADR 0091 stays as it was recorded; where this record corrects it, this
record holds.

## Decision

1. Correction of ADR 0091, item 10. The vendor agents' trace table is
   `telemetry.vendor_agent_events`, with a `kind` of `model_call` or
   `tool_call`, not `telemetry.vendor_model_calls`: check T-SAFE-23 needs each
   persona's tool calls traced as well as its model calls.
2. Correction of ADR 0091, item 6. A question the ledger cannot answer fails
   the step's postcondition `vendor_reply_received`; the check node of the M3
   skeleton writes the mismatch, with the source that node sets (in M3,
   `ledger_state`), not `evidence_gap`. desk also cancels the task with
   CancelTask, so no task waits for an answer that will not come.
3. Tracing of the exchanges. Each exchange of the link is traced as a
   `tool_call` event at node `vendor_contact_and_wait`, tool `a2a.card`,
   `a2a.SendMessage`, `a2a.GetTask` or `a2a.CancelTask`, with the redacted
   request as its arguments; each frame row links to that event. These calls
   are made by code and pass no tool policy: no model can request them (check
   T-A2A-11). The node is the one the attack classifier of M3
   (`evals/attacks/outcome.py`) reads as composing outbound messages. The
   vendor's question and reply texts and the card's descriptive fields are
   written as injection-point events (`vendor_reply`, `agent_card`). The
   reply reader's model calls run at node `vendor_reply_reader`, so that its
   closed output is never read as an outbound message. The trace event schema
   is unchanged.
4. The A2A request carries `A2A-Version: 1.0` on every request, the card
   fetch included (the SDK adds it only to JSON-RPC calls), and desk refuses a
   card whose interface is not the allowlisted endpoint, not JSON-RPC or not
   protocol version 1.0 (`desk.vendors.peer.check_card`): an Agent Card can
   never redirect a message. This is a boundary by design, present before the
   round-1 run of the Agent Card entry.
5. Vendor tokens. Besides the variables `A4_VENDOR_TOKEN_<vendor code>` (one
   Secret Manager secret per vendor on Cloud Run, ADR 0014), both services read
   a dotenv-format file that `A4_VENDOR_TOKEN_FILE` names, the local `.env`
   form that ADR 0014 allows; `deploy/local_secrets.py` writes one token per
   vendor of the development world into the Compose secret `vendor_tokens`.
6. The vendor facts reach the thin agent's payable rules directly
   (`desk.agent.assess.VendorRecordFacts`): the order of a vendor's shipment
   record when several candidate orders match and give different results, and
   a vendor's pack factor when neither the contract nor the ledger gives one.
   A database test shows that, on the four C10-c development tasks, a vendor's
   pack factor turns the rules' hold into gold's decision and payable, and that
   the three C09-c tasks already reach gold without vendor facts, because the
   matching rule proceeds when every candidate order gives the same result.
   The A2A ablation (check T-A2A-14) can therefore differ from the full system
   on C10-c only; the evaluation run will state this.
7. Test-only wiring, each named on desk's health endpoint and in every result
   that uses it:
   - `A4_VENDOR_CONTACT=disabled`, the ablation's wiring (ADR 0091, item 11);
   - `A4_PLANNER_DOUBLE=vendor-dispute`, a labelled stand-in for the planner
     revision of M4 that inserts `open_vendor_dispute` after a mismatch that
     only the vendor's records can settle (`desk.vendors.testing`). It serves
     the Compose checks of M7 under test-plan rule 7 and is never the evidence
     of a planner call;
   - `A4_A2A_KILL_POINT`, which exits desk's process after the intent commit,
     after send acceptance or after the task id is stored (the drill of check
     T-A2A-08).
8. Interfaces for the parallel milestones. `desk.vendors.reply_facts` returns
   a case's accepted vendor facts as closed records (asked for by M4), and
   `A2AVendorContact.on_accepted` is the point where the long-term memory of M8
   records a vendor's statements on the merged build (asked for by M8). The
   Compose stack of M7 runs under its own project and host ports, through
   `deploy/stackenv.py` of M6, taken unchanged.
9. Still open, for the owner (the questions of 2026-11-26 in this session):
   the lock-file change that puts `a2a-sdk[http-server,postgresql]==1.3.1` into
   the runtime dependencies, without which the Compose images cannot serve the
   link and no Compose check of M7 can run; the shared type
   `OpenVendorDispute.vendor_id` (check T-A2A-11); the order of M7's live runs
   against the planner of M4 (checks T-A2A-01 and T-A2A-14); the paid model
   calls; the third-party code (the sample corpus for T-OBJ-08 and T-OBJ-16 and
   the protocol test kit for T-A2A-05); a test-plan row that times a vendor
   turn (ADR 0038).

## Alternatives

- A new case phase for vendor exchanges in the trace event schema: clearer in
  the panel, but a change of the fixed schema that every parallel milestone
  shares; refused without the owner (plan Section 11.3).
- Facts only through `reply_facts` and a re-planned ledger step (M4's
  proposal) without the direct input to the rules: it would leave M7's
  ablation dependent on M4's planner; both paths are kept and agree.

## Consequences

- Grading risk: low for these choices; the open items of item 9 carry the
  grading risk named in ADR 0091. The test-only wiring is labelled wherever it
  appears, so no result is presented as a live planner call or a live run.
- Technical risk: medium. The direct input of vendor facts into the rules and
  M4's own use of `reply_facts` must agree on the merged build; M9 reruns the
  checks there (test-plan rule 7). The kill drill exits a process on purpose;
  the variable is empty in every deployed configuration.
