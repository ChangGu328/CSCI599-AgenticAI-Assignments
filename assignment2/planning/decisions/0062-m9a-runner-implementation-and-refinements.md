# ADR 0062: M9a Runner Implementation, and Refinements to ADR 0061 Made Before Any Scored Call

- Captured at (UTC): 2026-10-28T00:53:14.576711+00:00
- Status: agent decisions within the M9a scope (ADR 0060). They refine ADR 0061
  without changing its scored path, configurations, judges, or metrics. No scored
  call has been made. The coordinator or the owner may amend them before the run.
- Relevant milestone: M9 (part M9a). Checks T-EVAL-01, T-EVAL-05, T-ROUTE-04.
- Source: [start M9a](../prompts/2026-10-28T001601Z-start-m9a.md);
  [ADR 0061](0061-m9a-graph-path-ragas-protocol.md).

## 1. Files

`src/eval/ragas_eval.py` (the canonical entry point; CLI modes `--validate`,
`--plan`, `--online`), `src/eval/frozen_set.py`, `src/eval/graph_samples.py`,
`src/eval/judges.py`, `src/eval/report.py`; tests `tests/app/eval_doubles.py`
(labeled doubles), `tests/app/test_eval_graph_path.py`,
`tests/app/test_eval_frozen_set.py`; updates to `tests/app/test_rag_eval_runner.py`
and `tests/app/test_rag_analytics_opt_out.py`. No module outside `src/eval/` and
those tests changed.

## 2. No hook outside `src/eval/` was needed

- The final state of a turn already holds what a sample needs: `sources` (every
  source entry with its text, marker, chunk ID, PEP, and section), `citations`,
  `final_answer`, and `llm_routes`. The trace holds `llm_route`, `llm_call` (with
  usage and cost per attempt), `citation_check`, and the tool events.
- The runner reuses M4's live-check helpers without changing them:
  `src.graph.live_check.run_one` (one turn through `stream_turn`, with the
  mid-turn cost stop), `_turn_record`, `ascii_text`, and `ascii_value`. If M6
  changes these, the runner is re-checked against them after `origin/main` is
  merged and before the scored run.
- Graph services are built as the API's runtime builds them
  (`GraphDeps.from_settings`, `build_graph`), without a checkpointer, with one
  fresh session per question (ADR 0061 Section 1).

## 3. The M2 chain runner is removed

The M2 dry-run path (`build_rag_chain` with a hand-picked generator), its local
price table (`PRICES`, `price_for`, `usage_cost`), and `make_generator` are gone
from `src/eval/ragas_eval.py`. The M2 evidence keeps its own commit. The evaluator
now prices only through `src/llm/pricing.py` and `src/rag/embeddings.py` (audit
G10, G21), and a test fails if a price table reappears in `src/eval/`.

## 4. Refinements to ADR 0061, found offline before any scored call

1. **Refusal rule.** A turn is a refusal when its final citation check reports
   `not_in_sources`, or when the scored response contains the fixed
   not-in-sources sentence (`src.rag.citations.NOT_IN_SOURCES`). Reason: when an
   agent cited sources and the finalize step then refused without a marker, the
   citation repair appends "Sources: [S#]" and the status becomes `cited`
   although the answer is a refusal. A labeled-double test covers both cases.
2. **Unmetered judge usage halts the run.** If a judge pass reports no token
   usage, the cost cap cannot be enforced, so the runner refuses all further
   work, lists the stop, and the run fails visibly.
3. **Primary judge by configuration** is a fixed table (`ANSWER_WRITER` in
   `src/eval/judges.py`): finalize runs on OpenAI when routed and on the forced
   provider otherwise, so the primary judge is Anthropic except for
   `forced-anthropic`, where it is OpenAI.
4. **Per-metric scoring.** Each metric is awaited separately
   (`single_turn_ascore`) instead of one `evaluate()` call, so one metric's
   failure gives NaN for that metric only (ADR 0061 NaN rule), and the runner
   stays inside one event loop with the graph.
5. **Parallel configurations** are optional (`--parallel`); all work shares one
   budget with reservations, so concurrent turns and judge passes cannot overshoot
   the cap together. Latency measured this way is local and under concurrent
   load; the report says so, and the live latency remains M9b.

## 5. The overlap-review criterion used for the frozen set

Recorded in `planning/evidence/m9a-ragas-overlap-review-round1-20261028.json`
before the pairs were judged: a pair is the same information need when the
compared question's expected answer would answer at least one of the new
question's explicit asks. Eight first-round questions met it and were replaced by
the same isolated author; the replacement request named PEP numbers to avoid but
no question text.

## 6. Disclosed costs outside the RAGAS budget

The independent author ran as a separate Claude Code CLI process on the owner's
Claude Code login. The CLI's own estimates were USD 2.80 (round 1) and USD 4.65
(round 2). These are not provider API charges of this project.

## Consequences and risks

- **Coupling to M4 helpers.** Importing `_turn_record` (a private helper) keeps
  one turn-record format across the M4 live check and M9a, at the cost of a hidden
  dependency; a test exercises it through the real graph.
- **Refusal rule change before the run.** It can only move a sample into the
  refusal list; the full faithfulness mean is unaffected, and the
  without-refusals mean is reported beside it.

## 7. Addendum before any scored call (2026-10-28T01:00:18Z)

The first ADR text is preserved in `planning/evidence/adr-0062-snapshot-20261028.md`.

1. **Type-aware estimates.** `get_document` returns every chunk of one PEP, so a
   summary turn reads 20 to 66 contexts for the PEPs in the frozen set, and context
   precision makes one judge call per context. The plan and the first-pass
   projections now use per-type estimates (contexts: fact and rationale 8, multi
   12, summary 35; judge pass: 0.07, 0.07, 0.10, and 0.35 USD). The plan for the
   frozen set is about 3,800 judge calls and USD 29.76 in all.
2. **Judge SDK retries.** Judge chat models are built with four SDK retries (the
   SDKs back off and honor retry-after), because a judge failure becomes NaN and
   is never rerun, and a parallel run raises the request rate. Graph calls keep
   the production settings, so the system under test is unchanged.
