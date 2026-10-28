# ADR 0061: M9a RAGAS Protocol: Graph-Path Samples, Two Cross-Provider Judges, Forced-Provider Comparison, and Pre-Registered Rules

- Captured at (UTC): 2026-10-28T00:24:49.213483+00:00
- Status: agent design within the owner's M9a decision (ADR 0060), written before
  the frozen set exists and before any scored call. The coordinator or the owner
  may amend it before the scored run; after the run it is not changed, only
  superseded.
- Relevant milestone: M9 (part M9a). Requirements RAG-05, ROUTE-04, ROUTE-07,
  SUB-07; checks T-EVAL-01, T-EVAL-05, T-ROUTE-04.
- Source: [start M9a](../prompts/2026-10-28T001601Z-start-m9a.md);
  [ADR 0060](0060-m9-split-into-m9a-and-m9b.md).
- Inputs: coordinator audit items G8, G10, G11, G17, G18, G21, G48, G59, G79;
  the installed sources of ragas 0.4.3 (`ragas/llms/base.py`
  `LangchainLLMWrapper`, `ragas/metrics/_faithfulness.py`,
  `_answer_relevance.py`, `_context_precision.py`, `_context_recall.py`); the
  `assignment2/` tree at d528e58.

## Context

The M2 runner scores answers from `build_rag_chain` with a model it picks itself.
No production request runs that chain: the deployed path is the supervisor graph
(Research Agent tool loop over `search_corpus`, then the routed finalize step).
Its judge was gpt-6-sol, which is also the production reasoning tier, its price
table duplicated `src/llm/pricing.py` without Anthropic, it truncated the set by
default, and it kept answers only in a Git-ignored folder (audit G8, G10, G11,
G21, G59).

## Decision

### 1. The scored path is the graph turn the API runs

- Each frozen question runs as one turn through `src.graph.runner.stream_turn`,
  the generator `POST /api/chat` consumes, on a graph built with
  `GraphDeps.from_settings` and `build_graph`, as the API's runtime builds it.
  Production settings apply (hop limit, turn deadline, timeouts, retrieval
  parameters, prompts, router rules).
- Each question gets a fresh session ID and no checkpointer, so no history
  exists; the API's in-process or Firestore saver would also start empty for a
  new session. Memory is not under test here.
- If M6 changes how the API builds its graph services, the runner follows that
  change before the scored run.

### 2. What is scored

- `user_input`: the frozen question.
- `response`: the turn's `final_answer` without the system-appended Notes section
  (`without_notes`), with `[S#]` and `[W#]` markers removed (`strip_markers`) and
  a bare trailing "Sources:" line (left by a citation repair) removed.
- `retrieved_contexts`: the text of every source in the turn's source registry
  (`state["sources"]`), in the order the agents first read them: corpus chunks
  from `search_corpus` or `get_document`, and web results from Tavily. These are
  exactly the passages the generator saw. The cited markers are recorded with
  each sample but do not filter the contexts: filtering to cited sources would
  inflate context precision.
- `reference`: the frozen reference answer.
- No context means an empty list; RAGAS then returns NaN or 0 as it defines.

### 3. Configurations

- `routed`: the production executor (`LLMExecutor(settings)`). This is the
  T-EVAL-01 result and the only source of the T-ROUTE-04 distribution.
- `forced-openai`, `forced-anthropic`, `forced-google`: the same graph with an
  evaluation-only executor, `LLMExecutor(settings, configured={...})`, in which
  only one provider counts as configured. Every call site then routes to that
  provider, and each `llm_route` event states that the others are "not
  configured". The override is built only in `src/eval/` and is never reachable
  from the API. These runs give the per-provider quality, latency, and cost
  comparison (T-EVAL-05) and the routed-versus-single-provider line (audit G18).

### 4. Judges

- Two judges score every sample of every configuration: OpenAI
  `gpt-6-sol` and Anthropic `claude-sonnet-5-5`, built with the production
  factory `src.llm.providers.build_chat_model` (no temperature for Anthropic,
  model maximum output), wrapped in RAGAS `LangchainLLMWrapper` with
  `bypass_temperature=True` (gpt-6-sol accepts only its default temperature;
  Anthropic must never receive one) and `bypass_n=True` (answer relevancy makes
  three separate calls instead of asking for `n=3`, which the M2 dry run did not
  get).
- Judge embeddings for answer relevancy: OpenAI `text-embedding-3-small`, the
  index's model.
- Primary judge per configuration: the judge whose provider did not write the
  final answer. Routed and forced-openai: Anthropic (finalize runs on OpenAI);
  forced-anthropic: OpenAI; forced-google: both are independent, and the
  Anthropic judge is listed first for comparability with the routed result.
  Every cell is reported under both judges, and a judge grading its own
  provider's answers is marked.
- Disclosed limit: in routed turns the Summary Agent drafts on Anthropic, so for
  summary questions the Anthropic judge grades a final answer that the OpenAI
  finalize step built from Anthropic drafts.
- Gemini is not a judge: it is the fast tier, and two judges are enough to
  separate every configuration from at least one judge.

### 5. Metrics and names

`Faithfulness`, `ResponseRelevancy` (answer relevance),
`LLMContextPrecisionWithReference` (context precision), and `LLMContextRecall`
(context recall), with RAGAS defaults (answer relevancy strictness 3). Reports
use the handout's names and give the RAGAS metric names once.

### 6. Pre-registered rules

1. **No truncation.** The runner always runs every question of the frozen set.
   It refuses to start unless the set's SHA-256 equals the freeze record. The
   report states `samples_requested`, which must equal the set size, and the
   run passes only if every configuration has a record for every question.
2. **NaN rule.** A NaN metric value (a RAGAS parse failure, a judge call that
   fails after RAGAS's own retries, or a response with no statements) stays NaN.
   Per metric the report gives the mean over finite values, the count `n`, and
   the IDs of NaN samples, plus a conservative mean that counts NaN and failed
   samples as 0. NaN samples are not rerun.
3. **Failure rule.** A turn that raises, is stopped at the cost cap, or ends
   with an empty answer is a failed sample. It is not scored, it is listed, and
   it counts as 0 in the conservative means. A partial answer with Notes is
   scored like any other answer.
4. **Refusal rule.** A refusal is a turn whose final citation check reports
   `not_in_sources`. The report gives the refusal count and IDs, and the
   faithfulness mean without refusals beside the full mean, because RAGAS can
   score a refusal as fully faithful.
5. **Run once.** The scored run happens once, on the frozen build, after the
   owner approves its budget. Its report is recorded unchanged, pass or fail.
   Nothing is tuned against the set; a change to production code after the run
   needs the owner's decision on a rerun.
6. **Cost cap.** Before each turn and each judge pass, the spend so far plus a
   projection (the largest metered cost of that kind so far, or a fixed first
   estimate) must stay within the hard cap; a running turn stops once it passes
   the remaining budget (the M4 live-check bound). A stop is reported, never
   hidden. Prices come only from `src/llm/pricing.py` (dated 2026-10-25) and
   `src/rag/embeddings.py`; the runner keeps no price table of its own.
7. **Retrieval label hits (information only).** For each sample the report
   gives the ADR 0014 document and section hits of the turn's corpus sources
   against the frozen labels. They are not a gate.
8. **Routing distribution.** From the routed configuration only: calls per
   provider and per rule, fallback attempts separately, and the rules that never
   fired. Forced-provider runs are reported separately and never counted toward
   T-ROUTE-04.

### 7. Records

- The summary report goes to `planning/evidence/` under a fresh name.
- The per-sample record (question, answer, response as scored, contexts,
  cited markers, routes, scores per judge, usage, cost, timings) is committed
  under `evaluation/m9/`. Corpus contexts are PEP text (public domain or CC0,
  ADR 0012) and are stored in full. Web contexts are stored as URL, title, and
  the SHA-256 of their text, not the text. Stored text is ASCII-normalized as in
  the M4 live check, with the SHA-256 of the raw text kept.
- Keys never enter any record; every value passes the redactor first.

## Proposed check amendments (not applied; they need the coordinator's OK)

- **T-EVAL-01** pass criterion: "Four metrics with concrete numbers over the
  whole frozen set, scored on answers and contexts produced by the deployed graph
  turn; `docs/evaluation.md` states the scored path, the generator routing, the
  judges, and the NaN and refusal counts."
- **T-EVAL-05** method and criterion: "The same frozen set through the graph with
  each routed provider forced (OpenAI, Anthropic, Google) and the routed
  configuration; one pricing source (`src/llm/pricing.py`); at least one judge
  from a provider other than the answer's for every configuration. Quality,
  latency, and cost compared per configuration and per call site."
- **T-ROUTE-04** criterion: "From routed graph runs only: each configured provider
  handles a nonzero share of normal calls; per-rule counts are published, and
  every rule that never fired is named and is covered by a forced-signal offline
  test."

## Alternatives

- **Keep scoring the LCEL chain.** Rejected: it is not the deployed path (G8,
  G59).
- **Score through `POST /api/chat`.** Not chosen: SSE frames carry citations
  without source text, so the contexts would be lost. The runner uses the same
  stream generator the endpoint consumes.
- **Contexts limited to cited sources.** Rejected: it would hide retrieval noise
  from context precision.
- **One judge.** Rejected: any single provider's judge grades its own answers in
  at least one configuration (G10).
- **Gemini as a third judge.** Not chosen: more cost for no configuration left
  without an independent judge.

## Consequences and risks

- **Cost.** Four configurations double-judged is about four times the answer
  cost of one routed run plus eight judge passes per question. The budget is
  reported to the owner before any call (ADR 0060).
- **Variance.** One run per configuration. Model output varies between runs, and
  the comparison has no confidence interval beyond the per-question spread,
  which the report gives.
- **Context length.** A turn that extracts long web pages gives long contexts,
  which raise judge cost; the cap bounds it.
- **Grading.** The headline numbers describe the shipped system, with a
  cross-provider judge. A low score is reported as measured.
