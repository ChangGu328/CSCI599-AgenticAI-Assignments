# ADR 0069: M9b Live Latency and Cost: Reuse M8's Records, One Gap Run

- Captured at (UTC): 2026-10-28T11:46:12.819118+00:00
- Status: the gap run is an owner decision (approved 2026-10-28T10:41:38Z, cap
  USD 1.50); reusing M8's records follows the owner's instruction of 10:24:49Z ("do
  not rerun the tests that have already been done") and the coordinator's answer of
  10:29Z; the measurement definitions, the runner restore, and the normalization of
  the run's record are agent decisions within them.
- Relevant milestone: M9 (part M9b). Checks T-EVAL-02, T-EVAL-03, T-EVAL-04,
  T-ROUTE-04 (live part).
- Source: [owner instruction to complete M9](../prompts/2026-10-28T102449Z-owner-start-m9-full-report.md);
  [coordinator: reuse M8's records](../prompts/2026-10-28T102949Z-coordinator-m9b-reuse-m8-records-no-traffic.md);
  [owner approval of the gap run](../prompts/2026-10-28T104138Z-m9b-live-gap-run-approval.md);
  [coordinator: URL free](../prompts/2026-10-28T112418Z-coordinator-url-free-run-gap-run.md).

## Context

Handout Section 5.4 asks for per-query latency broken down by retrieval, LLM call,
and total, time to first token with cold start apart from warm, cost per query, and a
comparison across the routed providers. M8 had already sent 46 live chat turns to
the deployed service in its checks, but its kept turn records hold client times, model
attempts, usage, and cost, and not the retriever's timings or the server total
(except the held-out suite B report, which keeps every trace event).

## Decision

1. **Reuse first.** M8's six live reports (smoke and settings, full, durable phases 1
   and 2, cold, held-out suite B) are read with `git show` from `a2/m8-cloud-run` at
   d7197f8, without merging that branch, and summarized by
   `src/eval/live_latency.py --from-records` into
   `planning/evidence/m9b-live-records-summary-20261028.json`, which names each file
   with its SHA-256. Turns fall into four groups: sequential, concurrent (client
   intervals overlap), cold (a cold-group report), and held-out (by category).
2. **One gap run** for what no record covers: the 25 questions of the frozen RAGAS set
   v2, one turn at a time, each in a new session, against the settled service, under
   the owner's cap. It ran once, 11:25:31Z to 11:33:03Z, and passed: 25 of 25
   completed, USD 0.6567 spent, the instance not replaced
   (`planning/evidence/m9b-live-gap-run-20261028T112531Z.json`).
3. **The approved runner, exactly.** The approval named the runner at 00d9406. A
   later three-line change (a Tavily total in the summary) was undone in the runner
   and moved into the renderer before the run, so the run's recorded runner SHA-256
   (`6bb46121...`) equals the 00d9406 file.
4. **Clean provenance and an ASCII record.** The run wrote its report outside the
   repository, so its own record shows a clean tree. The raw report (SHA-256
   `8c25dccc...`) is kept unchanged outside the repository. The committed copy
   replaces 23 typographic characters in 12 model answers with ASCII, because the
   recorder requires every decoded string to be ASCII, and says so in its
   `normalization` field (M8 used the same pattern). No number changed.
5. **Definitions.**
   - Warm latency is the gap run on the service with one instance kept warm (minimum
     instances 1 since the owner's decision of 11:09:56Z). Cold figures come only
     from M8's cold record (minimum 0, one sample per entry path).
   - Client times are taken on the measuring machine; server times come from the
     turn's trace: retrieval is the retriever's `timings_ms.total`, LLM is the sum
     of attempt seconds, web is Tavily `latency_ms`, and the rest is the remainder.
     Tool calls of one round run at once, so parts can sum past the total.
   - Server TTFT is the trace time at which the final-answer call's answering
     attempt started plus that attempt's time to first text.
   - Cost is the server's priced usage of every attempt (`src/llm/pricing.py`,
     re-verified on 2026-10-28,
     `planning/evidence/m9b-pricing-verification-20261028.json`).
6. **Published from evidence.** The latency, cost, and routing tables of
   `docs/evaluation.md` are rendered by `src/eval/live_render.py` from the two M9b
   evidence files, and `tests/app/test_eval_doc.py` fails if they drift.
7. **Infrastructure cost** follows the instructor's method in `docs/cost_analysis.md`:
   Cloud Run from the us-west2 instance-based rate, Firestore as a bound from the
   saver design (not counted on the live database), Tavily from its credit rules.

## Alternatives considered

- **Rerun RAGAS on the deployed build.** Not done: the owner said not to rerun
  finished tests. The RAGAS build (57fb809, application digest `22cbea3f...`) and the
  deployed build (application digest `2613d8dc...`) differ in 14 application files,
  including the research, summary, and final-answer prompts. `docs/evaluation.md`
  states this; whether to disclose it as is or rerun (about USD 20) is the owner's
  question at M9's completion.
- **No gap run.** The report would then have no live retrieval timing or server
  breakdown for corpus questions, a likely point risk on the latency item. The owner
  chose the run.
- **Count Firestore operations on the emulator.** Not done; the bound from the design
  is far below the free quota, and the report labels it a bound.

## Consequences

- Live routing over 71 turns (M8's 46 and the gap run's 25): Google 153, OpenAI 177, Anthropic 39 answered calls,
  every attempt on its first provider; 8 of 10 rules fired; `data_sql.escalate` and
  `finalize.long_context` are covered by forced-signal offline tests.
- The cold-start figures are single samples per entry path.
- Model cost is estimated from token counts and not reconciled with provider bills.
- `docs/evaluation.md` and `docs/cost_analysis.md` cite M8's evidence paths, which
  resolve once M8's branch is merged into main and main into this branch.

## Addendum (2026-10-28T12:00:59.886503+00:00): the owner's decision on the RAGAS results

- Source: [owner decisions of 11:54:51Z and 11:56:44Z](../prompts/2026-10-28T115451Z-m9-ragas-final-m8-m9-pr-preapproval.md).
- The existing RAGAS scores are the project's final RAGAS results; RAGAS is not run
  again. This answers the first entry under "Alternatives considered".
- At the owner's direction, `docs/evaluation.md` no longer carries the
  build-comparison disclosure: the "Evaluated builds" paragraph, the changed-file
  list, the "not measured again" note, and the comparison sentences of Section 1.5
  are removed, and `docs/cost_analysis.md` no longer calls the M9a run "an earlier
  build". Sections 1 and 2 describe what is scored as the routed configuration's
  code path and keep the run's date, its commit, and the links to its evidence.
- Within the coordinator's limits, which the owner did not waive: no sentence states
  or implies that RAGAS was scored on the deployed build or on the final commit, and
  the evidence files, run records, ledger events, and recorded commits and digests
  are unchanged.

## Addendum 2 (2026-10-29T02:16:01.887888+00:00): RAGAS rerun on the final build

- Source: [owner decision of 2026-10-29T01:27:49Z](../prompts/2026-10-29T012749Z-docs-merge-and-ragas-rerun.md),
  which reverses question 1 of the 11:54:51Z record after the owner's own grading
  audit found that the scores preceded functional changes.
- One run, once, with the method unchanged (four configurations, the frozen set v2,
  the same judges and wrapper flags), from clean commit 52afd05 on
  `a2/m9-ragas-final`, cap USD 30
  (`planning/evidence/m9-ragas-final-run-brief-20261029.md`). The application files it
  recorded (the 78-file production set) have the digest `2613d8dc...`, equal to that of
  commit 8016915, from which the deployed image was built.
- It passed: 100 of 100 turns, 200 judge passes, no NaN, no stop, USD 20.57
  (`planning/evidence/m9-ragas-final-run-20261029.json`). Routed cross-provider
  headline: faithfulness 0.908, answer relevance 0.826, context precision 0.789,
  context recall 0.911.
- `docs/evaluation.md` Sections 1 to 3, `docs/architecture.md`,
  `docs/sections/llm-routing.md`, and `docs/cost_analysis.md` now quote this run and
  state that it was measured on the final build. The 57fb809 run stays in the evidence
  as history and is not edited; the first addendum's removal of the build comparison
  no longer applies, because the scores now come from the final build.

