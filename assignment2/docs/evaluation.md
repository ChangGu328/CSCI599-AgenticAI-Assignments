# Evaluation

This report covers the four items of handout Section 5.4: RAGAS metrics, latency,
cost per query, and the comparison across the routed LLM providers.

| Section | Status | Where it is measured |
| --- | --- | --- |
| [1. RAGAS metrics](#1-ragas-metrics) | measured once (2026-10-28, passed) | local, on the merged M6 build (milestone part M9a) |
| [2. Provider comparison](#2-comparison-across-the-routed-providers) | measured in the same run | local, same run |
| [3. Routing exercised](#3-routing-exercised-in-real-turns) | measured in the same run | local, routed configuration only |
| [4. Latency](#4-latency) | pending M9b | the deployed Cloud Run URL |
| [5. Cost per query](#5-cost-per-query) | pending M9b | the deployed URL, with dated prices and bills |

Nothing in this file is an estimate presented as a measurement. A section without
numbers says so.

## 1. RAGAS metrics

### 1.1 Question set

- `evaluation/m9/ragas_questions_v2.json`: 25 questions over the PEP corpus, each
  with a reference answer and the `(PEP, section)` pairs that support it: 11 fact, 5
  rationale, 5 multi-PEP, and 4 summary questions, over at least 24 different main
  PEPs. About half name the PEP number; the rest describe the topic only.
- Frozen before any scored call by SHA-256
  `20995cfb698a893894ea375bc12b2077b59b1c93b3c27556aca064a4981c8a1b`
  (`planning/evidence/m9a-ragas-set-freeze-v2-20261028.json`). The runner refuses any
  other file, including the superseded first freeze (`ragas_questions.json`), whose
  R20 asked for the same facts as a development query; v2 replaces only that
  question.
- Written by an independent agent: a separate Claude Code CLI process in a fresh
  folder holding only the task text (`evaluation/m9/author_task.md`), the corpus
  manifest, and the 711 PEP texts. It ran with `--restricted` and only the file
  tools, so it could not read outside that folder, run a shell, use the web, or load
  an MCP server. All of its 101 tool calls are listed in
  `evaluation/m9/authoring/author_tool_calls.json`; none touched a path outside its
  folder. It never saw the code, prompts, development sets, or scores; in its
  replacement round it was given only a list of PEP numbers to avoid, with no
  question text.
- The tool log shows that for six questions the author wrote the reference without
  reading the cited sections, although its own report says it read them; this
  session then checked those six references against their sections and found each
  one supported (`planning/evidence/m9a-reference-support-review-20261028.json`).
- Checked before the freeze: every label is a heading of its PEP and matches an
  indexed chunk; an overlap check against the development sets
  (`evaluation/m2`, `evaluation/m4`) and the grader tasks led the same author to
  replace 8 questions that asked for the same facts as development or acceptance
  questions. A wider check before the run (whole-PEP and parent-heading labels, and
  PEP labels for the `evaluation/m4` queries) found that R20 asks for the same facts
  as a development query about PEP 701
  (`planning/evidence/m9a-ragas-overlap-review-round3-20261028.json`). The same
  isolated author replaced R20 with a question on PEPs 318 and 3129, outside every
  PEP the development sets use; the new set passed the same checks.

### 1.2 What is scored: the deployed path

Each question runs as one turn of the same LangGraph graph the API serves, through
`stream_turn`, the generator `POST /api/chat` consumes: supervisor, Research,
Summary, or Data Agent with their real tools, and the routed finalize step, with the
production prompts, router rules, retrieval parameters, and limits. Each question
gets a fresh session.

| RAGAS field | Value |
| --- | --- |
| `user_input` | the frozen question |
| `response` | the final answer, without the system's Notes section and without `[S#]`/`[W#]` markers |
| `retrieved_contexts` | the text of every source the turn read, in the order read: corpus chunks from `search_corpus` or `get_document`, and any web results. The graph state keeps each source's identity but not its text, so the evaluator recovers the text: chunks from the same index by chunk ID, web results as the Tavily client returned them, by URL. A source whose text cannot be recovered fails the sample and stops the run. |
| `reference` | the frozen reference answer |

Contexts are not limited to the cited sources, so context precision also counts the
passages the agents retrieved but did not use.

### 1.3 Judges and metrics

- Metrics (RAGAS 0.4.3, defaults): faithfulness (`Faithfulness`), answer relevance
  (`ResponseRelevancy`, three generated questions), context precision
  (`LLMContextPrecisionWithReference`), and context recall (`LLMContextRecall`).
- Two judges score every sample: Anthropic `claude-sonnet-5-5` and OpenAI
  `gpt-6-sol`, with `bypass_temperature=True` and `bypass_n=True`; answer relevance
  embeds with OpenAI `text-embedding-3-small`.
- **Headline: a cross-provider judge for every sample.** Each sample's writer is
  read from its own trace (the provider of the successful finalize call), and the
  headline score of that sample comes from a judge of a different provider. In the
  routed system finalize normally runs on OpenAI, so the Anthropic judge normally
  scores the headline; if finalize fell back to Anthropic for a sample, the OpenAI
  judge scores that sample instead. Each judge's own numbers are shown beside the
  headline, with the samples it graded for its own provider listed.

### 1.4 Rules fixed before the run (ADR 0061, ADR 0062)

- **No truncation.** All 25 questions run; a missing record fails the run.
- **NaN rule.** A NaN value stays NaN. Each mean is over finite values with its
  count `n`; a conservative mean counts NaN, failed, and not-scored samples as 0. A
  not-scored sample (the run stopped before its judge ran) is listed apart from
  NaN.
- **Failure rule.** A turn that errors, stops at the cost cap, gives an empty
  answer, has no successful model call (an outage), or falls back after finalize
  failed with no agent answer is listed and not scored. Fallback and partial
  answers that are scored are listed too.
- **Refusal rule.** An answer that is only the sentence saying the PEP sources do
  not answer the question (or whose final citation check says so) is a refusal;
  faithfulness is also given without refusals. A cited answer that declines one
  part is listed as a partial refusal, not a refusal.
- **Hard cap.** Every turn and judge pass reserves a typed projection first, and
  work is admitted only up to the cap minus a safety margin (USD 3 for the USD 45
  cap). A live guard sees each turn and pass after every model call and stops it
  once the total exposure passes that limit, so only calls already in flight can
  go further, and the margin covers them. Each judge call is priced on its own
  usage. The run passes only if spending stayed within the cap.
- **Run once.** The scored run happens once on the frozen build, and its records
  are kept unchanged.
- **Stops.** The run stops and is reported as failed at the cost cap, when a
  judge's usage is not metered, when a judge call fails for an infrastructure
  reason (rate limit, server error, connection, timeout, credentials), or when a
  graph turn raises. A judge output that cannot be parsed is a NaN, not a stop.

### 1.5 Results

One scored run on 2026-10-28 (06:05Z to 06:40Z), at commit `57fb809`, on the
merged build with M6, with the frozen set v2. It passed: all 25 questions answered in
all four configurations, 200 judge passes, no NaN, no stop, and USD 19.63 spent of the
USD 45 cap. The deployed system (`routed`) scores, with a judge from a different
provider than the answer's (cross-provider headline):

| Metric | Score |
| --- | --- |
| Faithfulness | 0.969 |
| Answer relevance | 0.837 |
| Context precision | 0.807 |
| Context recall | 0.888 |

No answer was a refusal. Context recall is lowest for the multi-PEP (0.700) and
summary (0.672) questions; their references cite more sections than the other types,
which may explain it, but the run does not test that. The two judges agree on faithfulness, answer relevance, and context
recall, but the OpenAI judge rates context precision higher than the Anthropic judge
in every configuration (for example 0.949 against 0.807 for `routed`), so context
precision depends noticeably on the judge.

**Evaluated build.** The run scored the application at commit
`57fb809d0ac1f184f88876ecaccffad2d50b775c`. The application files are every
`src/**/*.py` outside the evaluator (`src/eval/`), plus `static/*`, `main.py`,
`uv.lock`, `requirements.txt`, and `data/corpus/*`: 78 files. Their digest is
`22cbea3f572958fed2c180ee203d3bc5a54d25dafd2f861ca7be89242f37efc3`, the SHA-256 of
one `<path>:<sha256>` line per file in sorted path order, recorded under
`source_digests` in the run report. These files are identical to those of the M6
merge on main (`02d9a38`). The scores describe a build only if its application
digest is the same; a build with any changed application file was not scored by
this run. To print the digest of a checkout, run from the assignment directory:

```bash
uv run python -c "from src.eval.ragas_eval import source_digests; print(source_digests()['application_digest'])"
```

The tables below are rendered from the run report by `src.eval.render`, and a test
fails if they drift from it. Every answer, the response as scored, every context, and
every judge score are in `evaluation/m9/ragas_run_20261028T060521Z_samples.json`.

<!-- BEGIN m9a-results (rendered by src.eval.render; do not edit) -->

Report: `planning/evidence/m9a-ragas-run-20261028T060521Z.json` (questions SHA-256 `20995cfb698a...`, commit `57fb809d0ac1`, worktree dirty: False; passed: True; spent $19.6312 of a $45.0000 cap, within cap: True, largest single call $0.0770; Tavily calls: 11).

#### RAGAS, routed configuration (the deployed system)

| Metric | Judge | Mean | n | Conservative mean | NaN IDs | Failed or not scored IDs |
| --- | --- | --- | --- | --- | --- | --- |
| faithfulness | Cross-provider (headline) | 0.969 | 25 | 0.969 | none | none |
| faithfulness | Anthropic judge | 0.969 | 25 | 0.969 | none | none |
| faithfulness | OpenAI judge (self-judged 25) | 0.981 | 25 | 0.981 | none | none |
| answer relevance | Cross-provider (headline) | 0.837 | 25 | 0.837 | none | none |
| answer relevance | Anthropic judge | 0.837 | 25 | 0.837 | none | none |
| answer relevance | OpenAI judge (self-judged 25) | 0.835 | 25 | 0.835 | none | none |
| context precision | Cross-provider (headline) | 0.807 | 25 | 0.807 | none | none |
| context precision | Anthropic judge | 0.807 | 25 | 0.807 | none | none |
| context precision | OpenAI judge (self-judged 25) | 0.949 | 25 | 0.949 | none | none |
| context recall | Cross-provider (headline) | 0.888 | 25 | 0.888 | none | none |
| context recall | Anthropic judge | 0.888 | 25 | 0.888 | none | none |
| context recall | OpenAI judge (self-judged 25) | 0.889 | 25 | 0.889 | none | none |

- Refusals: 0 (none). Faithfulness without refusals, cross-provider: 0.969 (n = 25).
- Partial refusals (a cited answer that declines one part): none.
- Failed samples: 0. Fallback answers: none. Partial answers (with Notes): none.
- Final answer written by: openai 25. Headline judges used: anthropic 25.

#### By question type (routed, cross-provider)

| Question type | Questions | faithfulness | answer relevance | context precision | context recall |
| --- | --- | --- | --- | --- | --- |
| fact | 11 | 0.962 | 0.833 | 0.822 | 1.000 |
| multi | 5 | 1.000 | 0.814 | 0.677 | 0.700 |
| rationale | 5 | 0.950 | 0.893 | 0.879 | 1.000 |
| summary | 4 | 0.971 | 0.805 | 0.838 | 0.672 |

#### Quality by configuration

| Configuration | Judge | faithfulness | answer relevance | context precision | context recall |
| --- | --- | --- | --- | --- | --- |
| `routed` | Cross-provider (headline) | 0.969 (n 25/25; cons. 0.969) | 0.837 (n 25/25; cons. 0.837) | 0.807 (n 25/25; cons. 0.807) | 0.888 (n 25/25; cons. 0.888) |
| `routed` | Anthropic judge | 0.969 (n 25/25; cons. 0.969) | 0.837 (n 25/25; cons. 0.837) | 0.807 (n 25/25; cons. 0.807) | 0.888 (n 25/25; cons. 0.888) |
| `routed` | OpenAI judge (self-judged 25) | 0.981 (n 25/25; cons. 0.981) | 0.835 (n 25/25; cons. 0.835) | 0.949 (n 25/25; cons. 0.949) | 0.889 (n 25/25; cons. 0.889) |
| `forced-openai` | Cross-provider (headline) | 0.966 (n 25/25; cons. 0.966) | 0.832 (n 25/25; cons. 0.832) | 0.818 (n 25/25; cons. 0.818) | 0.877 (n 25/25; cons. 0.877) |
| `forced-openai` | Anthropic judge | 0.966 (n 25/25; cons. 0.966) | 0.832 (n 25/25; cons. 0.832) | 0.818 (n 25/25; cons. 0.818) | 0.877 (n 25/25; cons. 0.877) |
| `forced-openai` | OpenAI judge (self-judged 25) | 0.966 (n 25/25; cons. 0.966) | 0.829 (n 25/25; cons. 0.829) | 0.952 (n 25/25; cons. 0.952) | 0.855 (n 25/25; cons. 0.855) |
| `forced-anthropic` | Cross-provider (headline) | 0.981 (n 25/25; cons. 0.981) | 0.783 (n 25/25; cons. 0.783) | 0.936 (n 25/25; cons. 0.936) | 0.916 (n 25/25; cons. 0.916) |
| `forced-anthropic` | Anthropic judge (self-judged 25) | 0.970 (n 25/25; cons. 0.970) | 0.815 (n 25/25; cons. 0.815) | 0.754 (n 25/25; cons. 0.754) | 0.924 (n 25/25; cons. 0.924) |
| `forced-anthropic` | OpenAI judge | 0.981 (n 25/25; cons. 0.981) | 0.783 (n 25/25; cons. 0.783) | 0.936 (n 25/25; cons. 0.936) | 0.916 (n 25/25; cons. 0.916) |
| `forced-google` | Cross-provider (headline) | 0.922 (n 25/25; cons. 0.922) | 0.844 (n 25/25; cons. 0.844) | 0.725 (n 25/25; cons. 0.725) | 0.849 (n 25/25; cons. 0.849) |
| `forced-google` | Anthropic judge | 0.922 (n 25/25; cons. 0.922) | 0.844 (n 25/25; cons. 0.844) | 0.725 (n 25/25; cons. 0.725) | 0.849 (n 25/25; cons. 0.849) |
| `forced-google` | OpenAI judge | 0.939 (n 25/25; cons. 0.939) | 0.829 (n 25/25; cons. 0.829) | 0.935 (n 25/25; cons. 0.935) | 0.832 (n 25/25; cons. 0.832) |

Each cell: the mean over finite scores (n of the questions), then the conservative mean, which counts NaN, failed, and not-scored questions as 0.

#### Cost and local latency by configuration

| Configuration | Answered | Refusals | Cost per query (mean) | Cost per query (max) | Turn s p50 | Turn s p95 | First token s p50 | Section hit rate | Contexts per answer | Failed provider attempts |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `routed` | 25/25 | 0 | $0.0209 | $0.0477 | 15.0 | 23.3 | 14.0 | 1.00 | 7.4 | none |
| `forced-openai` | 25/25 | 0 | $0.0261 | $0.0582 | 12.4 | 21.8 | 10.9 | 1.00 | 7.9 | none |
| `forced-anthropic` | 25/25 | 0 | $0.0557 | $0.1485 | 19.0 | 36.1 | 15.1 | 1.00 | 8.4 | none |
| `forced-google` | 25/25 | 0 | $0.0103 | $0.0200 | 18.4 | 25.8 | 16.0 | 1.00 | 6.9 | none |

#### Cost and time per call site

| Configuration | Call site | Calls | Answered by | Cost per call | Call s p50 |
| --- | --- | --- | --- | --- | --- |
| `routed` | `finalize` | 25 | openai 25 | $0.0033 | 2.0 |
| `routed` | `research_synthesis` | 58 | openai 58 | $0.0068 | 2.2 |
| `routed` | `supervisor` | 50 | google 50 | $0.0009 | 2.6 |
| `forced-openai` | `finalize` | 25 | openai 25 | $0.0034 | 2.0 |
| `forced-openai` | `research_synthesis` | 58 | openai 58 | $0.0075 | 2.4 |
| `forced-openai` | `supervisor` | 50 | openai 50 | $0.0027 | 2.0 |
| `forced-anthropic` | `finalize` | 25 | anthropic 25 | $0.0131 | 5.3 |
| `forced-anthropic` | `research_synthesis` | 55 | anthropic 55 | $0.0146 | 3.8 |
| `forced-anthropic` | `supervisor` | 53 | anthropic 53 | $0.0050 | 2.2 |
| `forced-google` | `finalize` | 25 | google 25 | $0.0022 | 4.0 |
| `forced-google` | `research_synthesis` | 60 | google 60 | $0.0026 | 2.4 |
| `forced-google` | `supervisor` | 50 | google 50 | $0.0010 | 2.6 |

#### Routing in the routed configuration

| Rule (first attempt) | Route decisions |
| --- | --- |
| `data_sql.escalate` | 0 |
| `data_sql.fast` | 0 |
| `finalize.complex_direct` | 0 |
| `finalize.direct` | 0 |
| `finalize.integrate` | 25 |
| `finalize.long_context` | 0 |
| `research.grounded` | 58 |
| `research.long_context` | 0 |
| `summary.long_context` | 0 |
| `supervisor.fast` | 50 |

- Successful calls by provider: google 50, openai 83.
- Fallback decisions: 0.
- Rules that never fired: `data_sql.escalate`, `data_sql.fast`, `research.long_context`, `summary.long_context`, `finalize.long_context`, `finalize.complex_direct`, `finalize.direct`.

<!-- END m9a-results -->

## 2. Comparison across the routed providers

- **Configurations.** `routed` is the production system. `forced-openai`,
  `forced-anthropic`, and `forced-google` run the same graph with an
  evaluation-only executor in which one provider is configured, so every call site
  uses it. That override exists only in `src/eval/` and is never reachable from the
  API.
- **Same set, same judges, one price table.** All four configurations answer the
  same 25 questions; both judges score every answer; cost is provider-reported token
  usage times the dated prices in `src/llm/pricing.py` (verified 2026-10-25) plus
  embeddings.
- **Judge independence.** Both judges score every answer, and each sample's
  headline score comes from a judge whose provider did not write that answer; the
  samples each judge graded for its own provider are listed.

Results (tables in Section 1.5: quality by configuration, cost and local latency,
cost and time per call site):

| Configuration | Faithfulness | Answer relevance | Context precision | Context recall | Cost per query (mean) | Turn s p50 (local) |
| --- | --- | --- | --- | --- | --- | --- |
| `routed` (deployed) | 0.969 | 0.837 | 0.807 | 0.888 | $0.0209 | 15.0 |
| `forced-openai` | 0.966 | 0.832 | 0.818 | 0.877 | $0.0261 | 12.4 |
| `forced-anthropic` | 0.981 | 0.783 | 0.936 | 0.916 | $0.0557 | 19.0 |
| `forced-google` | 0.922 | 0.844 | 0.725 | 0.849 | $0.0103 | 18.4 |

Quality columns are the cross-provider headline. For `forced-anthropic` that is the
OpenAI judge (the answers are Anthropic's), and the OpenAI judge rates context
precision higher in every configuration, so that column is not comparable across
rows; under the same Anthropic judge `forced-anthropic` scores 0.754.

- The routed system matches an all-OpenAI system on every metric within about 0.01,
  at about 20 percent lower cost per query, because the supervisor's calls run on
  Gemini.
- An all-Anthropic system has the highest faithfulness and context recall but the
  lowest answer relevance, at about 2.7 times the routed cost per query.
- An all-Gemini system is the cheapest (about half the routed cost) but has the
  lowest faithfulness and context precision.
- Latency here is local, with all four configurations running at once; the live
  latency is M9b.

## 3. Routing exercised in real turns

From the routed configuration of this run only (forced-provider runs are not
counted; table in Section 1.5):

- 133 successful calls: Gemini 50 (`supervisor.fast`) and OpenAI 83
  (`research.grounded` 58, `finalize.integrate` 25). There were no fallbacks.
- Anthropic handled no call. The supervisor sent every question to the Research
  Agent, including the four summary requests, so the Summary Agent and its
  `summary.long_context` rule did not run. No research call's sources crossed the
  long-context threshold, and no question was routed to the Data Agent.
- Seven of the ten rules never fired in these turns: `data_sql.escalate`,
  `data_sql.fast`, `research.long_context`, `summary.long_context`,
  `finalize.long_context`, `finalize.complex_direct`, and `finalize.direct`. Each is
  covered by a forced-signal offline test (`tests/app/test_router_rules.py`), and the
  live held-out and grader-task runs are where the other agents and providers are
  exercised.

## 4. Latency

Pending M9b: per-query wall-clock time broken down by retrieval, LLM calls, and
total, time to first token, and cold-start versus warm figures, measured against the
deployed Cloud Run URL. Warm figures will be the representative latency, with the
cold start reported separately. The local timings recorded with the M9a run are not
a substitute.

## 5. Cost per query

Pending M9b: cost per query on the deployed service from provider-reported token
usage and dated prices, reconciled with provider bills where available, with
embedding, Tavily, Cloud Run, and Firestore costs, following the instructor's
`cost_analysis.md` method. The M9a run's token-based cost per query per
configuration will appear in Section 2.

## Reproducing

```sh
uv run --frozen python -m src.eval.ragas_eval --validate \
    --questions evaluation/m9/ragas_questions_v2.json
uv run --frozen python -m src.eval.ragas_eval --plan \
    --questions evaluation/m9/ragas_questions_v2.json \
    --freeze-record planning/evidence/m9a-ragas-set-freeze-v2-20261028.json
uv run --frozen python -m src.eval.ragas_eval --online --env-file .env \
    --questions evaluation/m9/ragas_questions_v2.json \
    --freeze-record planning/evidence/m9a-ragas-set-freeze-v2-20261028.json \
    --max-usd <cap> --report <fresh path> --samples <fresh path>
```

`--validate` and `--plan` make no network call. `--online` makes paid provider
calls and needs the corpus index (built by `python -m src.rag.ingest build`).
