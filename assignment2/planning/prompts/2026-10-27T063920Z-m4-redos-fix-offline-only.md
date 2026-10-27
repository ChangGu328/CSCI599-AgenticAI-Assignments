# Owner Decision: Fix the Marker-Regex Backtracking Defect, Offline Checks Only

- Captured at (UTC): 2026-10-27T06:39:20.370410+00:00
- Source: project owner, through a structured question in the coordinating Claude
  Code session, relayed to this M4 session on 2026-10-27 with the coordinator's
  delta audit of PR #29 (head `35ad7fa`). This session did not see the original
  exchange.
- Capture mode: the coordinator's English translation of the selected option and
  of its option text, as relayed. The Chinese original is not copied into the
  repository. The findings and steps paraphrase the coordinator's message.
- Relevant milestone: M4. Requirements RAG-04, RAG-10, REL-03, MCP-07, ORCH-05,
  SEC-03; checks T-RAG-08, T-ORCH-05, T-MCP-04 (M4 part).
- Authority: explicit owner decision to fix on `a2/m4-supervisor-agents` with
  offline checks only. It allows no live run and no spend. The owner had earlier
  said to merge if the checks are clean. They are not clean, so PR #29 is not
  merged.
- Working branch: `a2/m4-supervisor-agents`, head `35ad7fa` (PR #29, open).

## Decision (coordinator's translation)

Selected option: "Fix, offline checks only (recommended)".

Option text (coordinator's translation): add regression tests for the stream
filter, for `check_markers`, and for the history path, each with a time bound.
Add a committed test that the old and new regular expressions are equivalent.
Show from the last live report that the affected paths were not triggered, and
record why the live evidence stays valid. No spend.

## Findings to fix (paraphrase)

- **B1, blocking.** The marker-group regular expression in
  `src/agents/sources.py` backtracks catastrophically on an unclosed or broken
  group of bare numbers (`[S1, 2, 3, ...`). The cause is a separator that ends
  in whitespace, followed by an item that may start with whitespace.
  - The coordinator measured `strip_markers` at `35ad7fa`: 0.018 s for 16
    numbers, 0.29 s for 20, and 1.15 s for 22. This session reproduced the
    growth: 0.019 s for 16, 0.38 s for 20.
  - It is reachable from the finalize stream, from `check_markers`, and from
    `history_text`, which runs on every earlier user message before the length
    cap.
  - The work is CPU-bound, so turn deadlines cannot stop it.
  - Fix: an item of the form `(?:[SW]\s*)?\d+`. Add time-bounded regression
    tests on all three paths, including the degenerate `[S1, 1, 1, ...` case,
    and a differential equivalence test between the old and new patterns.
- **The same shape in M2.** `src/rag/citations.py` (merged in M2) has the same
  shape. It is not changed in this PR; it is recorded as an M6 input (T-REL-03,
  T-SEC-05).
- **L1.** A tail open at the end of the answer is accepted whenever it matches
  the marker character class. Ordinary words are then dropped, and invalid
  markers are invented. Accept the tail only if it matches the group grammar
  with the closing bracket omitted.
- **L2.** After an invalid marker at the very end is removed, the streamed text
  ends with a space that the stored answer does not have. Hold trailing
  whitespace and drop it at the end; add a graph test.
- **L3.** A group with 48 or more whitespace characters after `[` bypasses the
  stream check. Keep holding the prefixes of a group.
- **M1.** Tool calls with malformed JSON arguments (`invalid_tool_calls`) skip
  the not-run handling. Treat each one as a call that is not run, with the
  problem "invalid arguments: not valid JSON" and an agent error. Count the
  round as a tool round, and add a test.
- **Tavily client:**
  - an HTTP 429 on the `notifications/initialized` request is classified
    `unknown` and is not retried;
  - a retry that is waiting still reaches the server after the breaker opens or
    an auth failure marks Tavily unavailable;
  - a huge `retry_after` or status value raises out of `call()`;
  - the cross-field settings validator rejects configurations that were valid
    before, so the wait is capped at run time instead.
- **Worker guard.** A failure after `node_end` reports twice and drops recorded
  errors.

## Records requested (paraphrase)

- An addendum record and an event, with no edits to hashed files. It states:
  - (a) the v2 completion record wrongly says `fc91ec9` was cited only through
    the verdict;
  - (b) T-ORCH-01's evidence is offline v6, not v5;
  - (c) offline v6's per-file source is the `m4-full-regression-v6` run;
  - (d) SEC-03's M4 part is that unbound tool calls are rejected, and T-SEC-05
    is M6;
  - (e) the degraded-web turn also reached `AGENT_MAX_TOOL_ROUNDS`;
  - (f) why ADR 0029 decision 3 lost a sentence after its first snapshot;
  - (g) the T-MCP-04 M4 claim covers only the tested failure kinds. A
    persistent 429 and a transport drop in full graph turns are added now if
    possible, as the coordinator prefers;
  - (h) why the live evidence at `ed6bc15` stays valid.
- Update the v3 row of `evaluation/m4/README.md` with every outcome.
- Add "partly superseded by" back-references to ADRs 0026, 0028, and 0029.
- Record the M2 `citations.py` defect as an M6 input.

## Then (paraphrase)

1. Run every offline check on a clean tree, plus the full ADR 0005 exact-head set
   on the new head, including the export, the Firestore emulator, and Gitleaks.
2. Push the same branch to update PR #29. The coordinator considers this push
   covered by the owner's earlier approval for this branch. If this session
   considers it not covered, it stops and asks.
3. Post a new exact-head comment for the new head.
4. Stop and report. Do not merge; the coordinator verifies and merges.

## Notes recorded by this session

- The owner's direct approval in this session (05:59 UTC, saved for the next
  work unit) named one push and one comment for `35ad7fa`. AGENTS.md requires
  asking before every push unless the owner authorized that exact action. A
  push of a new head is a different action, so this session asks the owner
  directly before the push in step 2. Relayed text from another session is not
  an approval in this session.
- The AGENTS.md loop-guard sentence (ADR 0025) is applied only if the owner
  confirms it directly here. Otherwise it carries to M5.
