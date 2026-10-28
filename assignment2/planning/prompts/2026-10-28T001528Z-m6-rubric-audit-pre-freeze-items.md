# Coordinator: Rubric Gap Audit Routing and the Pre-Freeze Items for M6

- Captured at (UTC): 2026-10-28T00:15:28Z
- Source: two messages from the coordinating Claude Code session, received by this M6
  session at about 00:14Z. The first routes the coordinator's rubric gap audit. The
  second relays the owner's decisions of 2026-10-27T23:45:48Z; that record is
  committed unchanged at `2026-10-27T234548Z-rubric-audit-decisions.md` and is not
  paraphrased here.
- Capture mode: the coordinator's English text, paraphrased below.
- Relevant milestone: M6, before the freeze.
- Authority: coordinator decisions under the owner's standing delegation; the four
  owner-approved changes come from the owner record.

## The audit

- The coordinator's read-only rubric gap audit of main d528e58 is finished (156
  agents, two verifiers per gap, and a critic). This session commits the audit file
  unchanged as evidence, with an event:
  `planning/evidence/rubric-gap-audit-d528e58-20261027.md`, sha256
  286fd1526ccc0854361be74c3676594aa16d3f416dece2d0c0b7beaf25d95c4f. Each item's
  "Coordinator's home" gives its routing.

## Do not freeze yet; land these first

These follow the P1 to P15 rules: a test that fails on d528e58, a probe or
fault-matrix coverage, and a recorded regression power. This session may change their
files.

- G3: raw per-turn source text is checkpointed, so one heavy turn can exceed
  Firestore's 1 MiB document limit. Keep bulk text out of checkpointed state, or bound
  it. An oversize write must become a reported state_save failure, never a failed
  turn. Add an emulator case.
- G4: the supervisor and finalize protect only their LLM calls. Add catch-alls (a
  default route, a fallback answer, an agent_errors entry), and add both to the fault
  matrix.
- G16: the route reason contradicts itself ("a document of about 0 tokens is
  long-context synthesis"). Make the explain text truthful when the size is not yet
  known. The router rules are hashed into the freeze.
- G36: a secret with a trailing newline breaks every provider and Tavily call and is
  misreported. Strip surrounding whitespace from every key setting, with a test.
- G40, the code part: after a background warm-up discovery timeout, do not open the
  60 s Tavily-unavailable window, so the first request discovers again at once. The
  CPU settings are M8's.
- G44: a Tavily call cut off by the agent's tool time limit is traced as a plain
  tool_call. It must emit mcp_tool_call (fixing the docs claim instead is possible,
  but the trace fix is preferred).
- G74: when `K_SERVICE` is set and the state backend is memory, /health reports
  conversation memory as degraded with a plain reason. M8 also asserts the firestore
  backend on every deploy.
- G65: the traceability blind spots (a requirement row without a check for a
  milestone it names, and a milestone range that is not parsed).
- Dispositions only, no code: G6, G39, G66, G83 (the per-process session gate across
  Cloud Run instances; the critic rates it a nit). Document the residual risk and
  whether a Firestore lease is worth it.

## Owner items (decided at 23:45:48Z; see the owner record)

- G1/G68 (loop guard), G70/G78 (Summary Agent URL and pasted text), G60 (reload
  continues the session), G84 (rate and spend limits). The coordinator's relay adds:
  - G1/G68: the extra round keeps tools bound but runs nothing it requests; a
    guard-only case where the model simply answers ends "answered". An acceptance
    check: the page's real-time example and ordinary queries end "answered" with no
    loop-guard Notes, using doubles that use all 3 rounds and then answer.
  - G70/G78: `tavily_extract` through the same Tavily MCP client (discovery,
    redaction, breaker, `mcp_tool_call` tracing); a user URL is cited as a web
    source and pasted text as the user's own text; supervisor routing rules and docs
    for both; both GT rows ("Summarize this page: <URL>" and "Summarize the following
    text: ...") join run 2; 1 Tavily credit per extraction.
  - G60: this session owns the backend, an endpoint returning a session's stored
    conversation (user and assistant messages, redacted, bounded) from the
    checkpointer, with defined behavior for unknown and missing sessions, consistent
    with the Reset/no-leakage rule (T-UI-07). Send the coordinator the exact API
    contract as soon as it is fixed; a2-m6-ui builds the page side. Add a T-STATE/T-UI
    check: reload, then a follow-up that uses the earlier turn.
  - G84: about 60 turns per hour per IP from the first `X-Forwarded-For` hop on Cloud
    Run; a daily global spend ceiling from the trace costs (src/llm/pricing.py), a
    setting with a documented default this session proposes (M8 confirms it with the
    owner); a clear error then done, or HTTP 429 with a plain message, never a hang;
    /health reports when the ceiling is near or reached; send the coordinator the
    error code and message; test in the fault matrix and in T-REL-03.

## Routing elsewhere

- Page items go to a2-m6-ui: G19, G26, G27, G73, and better page examples (G2, G55,
  G76, G41).
- Everything for M8, M9, and M10 stays in the audit as their inputs.
- M9a (a2-m9) and M10 preparation (a2-m10) start now. They work only in their own
  files: src/eval, evaluation/m9, and docs/evaluation.md for M9; docs/architecture.md,
  the README, and a new packaging script for M10. ADR ranges: M9 0060-0069, M10
  0070-0079. This session keeps its README edits to the status line only.
- Submission timing is the owner's decision near the due time and does not change
  this work.
