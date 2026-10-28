# Coordinator: ADC Ready, the Bounded Live T-STATE-01 Check May Run

- Captured at (UTC): 2026-10-28T01:53:35Z
- Source: one message from the coordinating Claude Code session, received by this
  M6 session at about 01:53Z, under the owner's approval of 2026-10-27T23:33:27Z
  (question 3, the live Firestore check; record
  `2026-10-27T233327Z-m6-m7-budget-r24-firestore-approval.md`).
- Capture mode: the coordinator's English text, paraphrased below.
- Relevant milestone: M6. Check T-STATE-01 (live part).
- Authority: the owner's approval at 23:33:27Z; the coordinator relays that its
  precondition (the owner's ADC file) is now met and sets the run conditions.

## The precondition

The owner ran the login; the Application Default Credentials file exists (type
authorized_user, with a quota project set).

## Conditions for the run

- Run it once the state code is final for the freeze (after P1/P2 and the G3
  oversize-write handling), so the live evidence matches the frozen code.
- Project `csci599-agenticai-510708`, database `(default)`, and this session's own
  root collection `csci599_a2_m6_live_<run id>`; stay under 150 writes.
- Record the project and database the client actually used and the credential type;
  never the account identity.
- Delete every document and verify the collection is empty afterwards; if cleanup
  fails, stop and report the leftover paths.
- Never print a token; never touch `langgraph_threads` or anything else in the
  database.
- It costs USD 0 inside the free quota; if the plan grows past that, stop and ask.
