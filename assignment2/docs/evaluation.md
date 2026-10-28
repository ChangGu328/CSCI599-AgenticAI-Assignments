# Evaluation

This report covers the four items of handout Section 5.4: RAGAS metrics, latency,
cost per query, and the comparison across the routed LLM providers.

| Section | Status | Where it is measured |
| --- | --- | --- |
| [1. RAGAS metrics](#1-ragas-metrics) | method fixed; numbers pending the one approved scored run | local, on the frozen build (milestone part M9a) |
| [2. Provider comparison](#2-comparison-across-the-routed-providers) | method fixed; numbers pending the same run | local, same run |
| [3. Routing exercised](#3-routing-exercised-in-real-turns) | pending the same run | local, routed configuration only |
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

Pending the one approved scored run. The tables will give, per metric: the mean,
`n`, the conservative mean, and the NaN and failed question IDs, under both judges;
the refusal count; and means per question type. Every per-question answer and score,
and every context, will be in the committed sample record: corpus contexts in full,
web contexts as URL, title, and SHA-256 of the text.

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

Results pending the same run: quality under both judges, cost per query, local
latency, and per-call-site cost, for each configuration, and the routed system
against each single-provider configuration.

## 3. Routing exercised in real turns

Pending the same run: from the routed configuration only, the route decisions per
provider and per rule, the fallbacks, and the rules that never fired in these turns.
Forced-provider runs are not counted here.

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
