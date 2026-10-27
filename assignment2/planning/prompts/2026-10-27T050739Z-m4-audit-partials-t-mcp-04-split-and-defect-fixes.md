# Owner Decisions on the M4 Completion Audit: Split T-MCP-04, Fix the Defects, Rerun Live

- Captured at (UTC): 2026-10-27T05:07:39.400273+00:00
- Source: project owner, through structured questions in the coordinating Claude
  Code session, relayed to this M4 session in one message on 2026-10-27, together
  with the coordinator's completion audit of `ebb1b5c`. This session did not see
  the original exchange.
- Capture mode: the coordinator's English translations of the selected options,
  as relayed. The Chinese originals are not copied into the repository.
  Everything outside the quoted option labels paraphrases the coordinator's
  message.
- Relevant milestones: M4; M5 and M6 (decision 1). Requirements MCP-07, REL-01,
  REL-03, RAG-04, RAG-10; checks T-MCP-04, T-RAG-08, T-REL-03, T-ORCH-07.
- Authority: explicit owner decisions (1 and 2). The defects and cleanup items
  are the coordinator's audit findings; decision 2 is the instruction to fix them.
- Working branch: `a2/m4-supervisor-agents`, head `ebb1b5c`.

## Audit result (paraphrase)

The coordinator independently re-ran the offline checks on a `git archive` export
of `ebb1b5c` (all passed) and confirmed T-ORCH-01 to T-ORCH-07, T-MCP-01 to
T-MCP-03, T-SEC-03 (M4 scope), and T-SEC-04, the live provider counts, the v3
pre-registration, the combine step, the disclosure of earlier failures, all 36
evidence hashes, and that production code is unchanged between `fc91ec9` and
`ebb1b5c` apart from `src/graph/live_check.py`. It found four partial results:
T-MCP-04, T-RAG-08 (two defects), and the loop-guard Notes requirement.

## Decision 1: T-MCP-04 (coordinator's translation)

Selected option: "Move to M5/M6 and correct (recommended)".

Effect (paraphrase):

- Split T-MCP-04 the way ADR 0025 split T-SEC-03. The "app starts" and "health
  degraded with HTTP 200" clauses move to M5, where `/health` and `main.py`
  exist.
- A genuine live mid-request failure (discovery succeeds, then a transport or 5xx
  failure during `tools/call`) and an unreachable-host case with a full graph turn
  plus a `dependency_status` reading move into the M6 fault matrix.
- Update the plan files with before and after snapshots.
- M4 records T-MCP-04 as passed at the graph and dependency-status level only.
- A superseding completion record corrects the T-MCP-04 claim in
  `m4-completion-20261027.json` (line 39): the live "mid-request" case was the
  invalid-key 401 relabeled, and the record must say so plainly.

## Decision 2: defects (coordinator's translation)

Selected option: "Fix, then rerun the full live suite (recommended)".

Effect (paraphrase):

- Fix the three defects and the cleanup items in M4, then run all offline checks
  on a clean tree.
- Then run the full live suite once on the final head with `--max-usd 0.50`. This
  decision pre-approves that run. If the pre-run estimate exceeds USD 0.50, or the
  run fails any criterion, stop and report before any further spend.
- The new run replaces the `fc91ec9` plus greeting verdict as M4's live evidence.
  The old files stay unchanged and are superseded.

## Defects (paraphrase of the audit)

- D1 (T-RAG-08, RAG-10): the citation repair path in `src/graph/finalize.py`
  discards the stream filter's invalid markers, so the final `citation_check`
  lists none. Keep them across the repair, with a test where the final answer
  has only invalid markers while the agents cited valid ones.
- D2 (T-RAG-08): a marker group longer than 48 characters passes
  `MarkerStreamFilter` unrewritten, so its invalid markers are streamed and
  stored but never traced. Also trace invalid markers from attempts discarded by
  `token_reset`, and handle an unterminated trailing marker such as `[W2` at the
  end of the stream. Add tests.
- D3 (loop guards, ADR 0025): the owner's chosen option said that dropped calls
  are traced as `not_run` and are also explained in the answer's Notes. Today the
  calls-per-round guard emits `not_run` events but no Notes line, while
  REQUIREMENTS.md (REL-03) and TEST_PLAN.md (T-REL-03) require one. Add the Notes
  line and a test, and correct the prompt record or ADR 0025 so the Notes
  requirement is traceable to the owner's choice.

## Cleanup (paraphrase; no owner decision needed)

- Invalid tool arguments produce no `agent_error` or Notes line.
- Guard the worker lines outside the `try` and finalize's failure path for
  exceptions other than `LLMCallFailed`.
- The `mcp_discovery` trace event must report the discovery outcome itself, not
  the client state after the call.
- Live tool: `--combine` must refuse duplicate query IDs; record HEAD and the dirty
  flag at the start of a run, and the combine run's own commit; keep the full
  answer, or at least which content key matched and where.
- Tests: `turn_end` completed and non-empty answer assertions in the summary-route
  and multi-agent end-to-end tests; replace a vacuous overall-health assertion; a
  graph-turn test for the 401-inside-result notice; a transport-drop-after-
  discovery test for the rediscover path.
- Docs and records: `duplicate_guard` in the `route_history` sources; ADR 0025's
  partial supersession in the ADR 0023 header and its stale Section 9 heading;
  stale text in `evaluation/m4/README.md` and the live-check docstrings; record
  that M2's T-RAG-05 / RAG-04 "removed and traced" clause is closed in M4, without
  editing M2 records; in the superseding completion record, correct the export
  note (`facb9c4` failed one test, fixed at `ebb1b5c`), state that the `fc91ec9`
  run's overall result was `passed: false`, list the failed foundation checks at
  `479bf31` and `e2a2199` and the dirty flags on the v4 recorder runs, and say
  that Tavily credits are excluded from the USD total.

## Not M4 (M6 inputs, paraphrase)

- The Research Agent reached `AGENT_MAX_TOOL_ROUNDS` in 3 of 7 knowledge turns,
  answering with a partial notice; in the multi-agent turn it re-verified the
  Data Agent's SQL count on the web.
- The median time to first token is about 22.5 s.

## Correction recorded by this session

The record `2026-10-27T024308Z-m4-live-follow-ups-and-review-fixes.md` paraphrased
the owner's loop-guard choice as: every call that is not run gets a `not_run`
trace event, and a forced final round adds a notice and a Notes line. According to
the coordinator, the option the owner selected also said that dropped calls get an
explanation in the answer's Notes. That record is hashed evidence and is not
edited; this record and ADR 0029 carry the correction.

## Still open

The AGENTS.md loop-guard sentence (ADR 0025) still needs the owner's direct
confirmation in this session. If it comes, it is applied before the final local
checks.
