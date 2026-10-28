# Owner Decisions of 23:45:48Z and Coordinator Relays: Audit Page Items, P1 Memory Statuses, Session History, Usage Limits

- Captured at (UTC): 2026-10-28T00:22:52.568355+00:00
- Sources (four messages from the coordinating session, received in this order):
  1. the rubric gap audit's page items, from the coordinator's read-only audit of main
     `d528e58` (`rubric-gap-audit-d528e58-20261027.md`, sha256
     `286fd1526ccc0854361be74c3676594aa16d3f416dece2d0c0b7beaf25d95c4f`, read for items
     G2, G19, G26, G27, G41, G55, G70, G73, G74, G76 only);
  2. item D's input: a2-m6's final `state_load`/`state_save` statuses after P1, relayed
     by the coordinator (source: a2-m6 at `dffec86`);
  3. the owner's answers at 2026-10-27T23:45:48Z, recorded by the coordinator in
     `rubric-audit-decisions-record-20261027T234548Z.md` (sha256
     `8ab562f4663ac788e17576a769caf3688d4cdbc009126b59153feea9db384607`; a2-m6 commits
     it; cited here, not copied), and the coordinator's items E to H built on them;
  4. a2-m6's fixed API contracts for items E and F,
     `m6-api-contracts-history-and-limits-20261028.md` (sha256
     `fb4344c30a4ac467e86b468d1c620e1fd6a444f7bbe22b661eacfff75164d803`; a2-m6 records
     the contract in ADR 0044). All hashes were checked when read.
- Capture mode: the owner chose options written in Chinese; the cited record is the
  coordinator's reviewed English rendering. Everything else paraphrases the
  coordinator's English messages and the contract file.
- Relevant milestone: M6 (page). Requirements and checks as in ADR 0049 plus T-UI-07
  (Reset isolation) for the session restore.
- Authority: owner decisions (question 1 of the 23:45:48Z record: all four pre-freeze
  changes; items E to H implement the page parts); coordinator instructions for the
  audit items and item D.
- Working branch: `a2/m6-ui-fixes`, head `a04344b` when captured.

## Owner decisions cited (question 1 of the 23:45:48Z record)

All four pre-freeze changes were selected: the loop guard is marked only when tools are
really wanted (G1, G68); the Summary Agent supports URLs (with `tavily_extract`) and
pasted text, cited as user-provided content (G70, G78); a page reload continues the
session, kept in sessionStorage and restored from conversation memory, with Reset
still starting a new session (G60, G23, G31, G67); lenient rate and spend limits on
the public endpoint with a clear message (G84). Questions 2 and 3 (M9a and M10
preparation; submission timing) belong to other sessions.

## Coordinator's work for this session (paraphrase)

- Audit items: G19 (show the full route reason, wrapped or expandable); G26 (the
  routing table's Why column must stay readable without horizontal clipping, checked
  in the built-in browser at about 1024 and 768 px); G27 (in an all-providers-down
  turn the trace says "Turn completed" while the page reports an error; the label must
  match the outcome, and a backend problem goes to the coordinator as a note); G73
  (the no-credential doubles page shows "Degraded: Corpus vector index" although
  retrieval works; make the doubles truthful or explain the badge); G2/G55/G76/G41
  (examples: replace or add queries that recorded live evidence shows producing two
  or more agents in one turn and the Summary Agent calling tavily_search, citing the
  evidence file and turn for each; the page part of M6 live run 2 verifies them).
- D: word every P1 status plainly in the Memory load and save trace rows, the routing
  memory line, and the health panel (backend and durability); a test per status;
  never a raw class name without a plain sentence. Statuses: load ok, empty, none,
  unavailable (+error_kind); save ok (write ok), unchanged, empty, none, not_used,
  failed (+error_kind, no messages), skipped (stopped turn), not_checked (+error_kind,
  read-back timed out after a confirmed write). Health `conversation_memory` gains
  backend, durable, store {status, failing, last, failures, bounds_seconds}, memory or
  Firestore fields, and a note when degraded.
- E (G60): keep the session ID in sessionStorage per tab; on load, restore the earlier
  turns read-only from `GET /api/sessions/{id}/messages` and continue the session;
  Reset writes a fresh ID before anything else (no leakage, T-UI-07); 422
  invalid_request discards the ID and starts a new session; 503 memory_unavailable
  keeps the ID and shows the message once; 503 service_unavailable keeps the ID and
  shows the message; busy shows the saved turns and notes that a reply is finishing;
  an unknown or expired session starts fresh with a plain notice. Labeled doubles in
  `serve_ui_doubles.py` for every status and error, with tests.
- F (G84): HTTP 429 `rate_limited` or `spend_limit_reached` with `message` and
  `retry_after_seconds`: show the message like 409 and 422 messages, keep the session
  and the typed question, re-enable Send, no wake notice, no raw JSON; give the new
  `/health` component `usage_limits` a plain name.
- G (G1): no page change expected; check that the status line reads correctly when the
  Notes wording appears.
- H (G70): render the new `tavily_extract` tool rows and the user-text citation kind in
  plain language; add a page example for summarizing a URL only after a2-m6 confirms
  the routing works.
- A contract change goes through the coordinator first. Report one head when A to H
  and the audit items are done; the coordinator verifies it before a2-m6 merges.

## Effect

- These items join A to D on `a2/m6-ui-fixes`, designed in ADR 0049 (revised), each with
  a test that fails before its fix, and checked in the browser over the labeled
  doubles where the doubles can produce the case.
