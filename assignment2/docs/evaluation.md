# Evaluation

This report covers the four items of handout Section 5.4: RAGAS metrics, latency,
cost per query, and the comparison across the routed LLM providers.

| Section | Status | Where it is measured |
| --- | --- | --- |
| [1. RAGAS metrics](#1-ragas-metrics) | measured on the final build (2026-10-29, passed) | local, on the application files of the deployed build |
| [2. Provider comparison](#2-comparison-across-the-routed-providers) | measured in the same run | local, same run |
| [3. Routing exercised](#3-routing-exercised-in-real-turns) | measured in the same run and live (2026-10-28) | local (routed configuration) and the deployed service |
| [4. Latency](#4-latency) | measured live (2026-10-28) | the deployed Cloud Run URL: warm from the M9b run and M8's live runs, cold from M8's cold-start record (milestone part M9b) |
| [5. Cost per query](#5-cost-per-query) | measured live (2026-10-28) | provider-priced token usage in the live traces; infrastructure in `docs/cost_analysis.md` |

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
  an MCP server. All 118 of its tool calls are listed: rounds 1 and 2 (101 calls) in
  `evaluation/m9/authoring/author_tool_calls.json`, and round 3, the R20 replacement
  (17 calls), in `evaluation/m9/authoring/author_tool_calls_round3.json`; none touched a
  path outside its folder. It never saw the code, prompts, development sets, or scores; in its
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

### 1.2 What is scored: the routed configuration's code path

Each question runs as one turn of the application's LangGraph graph, through
`stream_turn`, the generator `POST /api/chat` consumes: supervisor, Research,
Summary, or Data Agent with their real tools, and the routed finalize step, with the
application's own prompts, router rules, retrieval parameters, and limits. Each
question gets a fresh session.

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
  work is admitted only up to the cap minus a safety margin (USD 3 for the USD 30
  cap of the final-build run). A live guard sees each turn and pass after every model call and stops it
  once the total exposure passes that limit, so only calls already in flight can
  go further, and the margin covers them. Each judge call is priced on its own
  usage. The run passes only if spending stayed within the cap.
- **Run once per build.** A scored run happens once on a given build, and its
  records are kept unchanged.
- **Stops.** The run stops and is reported as failed at the cost cap, when a
  judge's usage is not metered, when a judge call fails for an infrastructure
  reason (rate limit, server error, connection, timeout, credentials), or when a
  graph turn raises. A judge output that cannot be parsed is a NaN, not a stop.

### 1.5 Results

**Measured on the final build.** One scored run on 2026-10-29 (01:33Z to 02:10Z), at
commit `52afd05`, with the frozen set v2. The application files it scored (the 78
files of the release's production set: `src/` outside `src/eval/`, `static/`,
`data/corpus/`, `main.py`, `uv.lock`, `requirements.txt`) have the digest
`2613d8dc4a24d9409bd36def66ad7d68faf667ac8b0569c8bb6d59e33c4836b3`, the same as at
commit `8016915`, from which the deployed image `sha256:4bed118e...` was built. The
run passed: all 25 questions answered in all four configurations, 200 judge passes,
no NaN, no stop, and USD 20.57 spent of the USD 30 cap. The routed configuration (the
system's production routing) scores, with a judge from a different provider than the
answer's (cross-provider headline):

| Metric | Score |
| --- | --- |
| Faithfulness | 0.908 |
| Answer relevance | 0.826 |
| Context precision | 0.789 |
| Context recall | 0.911 |

No answer was a refusal. Context recall is lowest for the multi-PEP (0.783) and
summary (0.800) questions, and faithfulness for the summary questions (0.825); their
references cite more sections than the other types, which may explain it, but the run
does not test that. The two judges agree within about 0.03 on faithfulness, answer
relevance, and context recall, but the OpenAI judge rates context precision higher
than the Anthropic judge in every configuration (for example 0.926 against 0.789 for
`routed`), so context precision depends noticeably on the judge.

An earlier run of the same set and method, on 2026-10-28 at commit `57fb809`, before
later changes to the prompts and the final-answer step, is kept as history
(`planning/evidence/m9a-ragas-run-20261028T060521Z.json`). Every RAGAS number in this
report comes from the final-build run. On the same frozen set, the routed
configuration's faithfulness changed from 0.969 in that run to 0.908. What the
samples (`evaluation/m9/ragas_final_run_20261029_samples.json`) show:

- Each of the 14 routed answers that scored below 1.000 (R05, R07, R08, R09, R10,
  R11, R17, R18, R19, R20, R22, R23, R24, R25; from 0.700 to 0.938) states a PEP
  header fact, a status or a target Python version, that none of its retrieved
  contexts contains. For example, R24 says "PEP 405 (Final, targeting Python 3.3)"
  and R20 says "PEP 318 (Final, targeting Python 2.4)". None of the 11 answers that
  scored 1.000 states such a fact.
- In the earlier run, 12 of the same 14 answers stated no such fact.
- The final build's research, summary, and final-answer prompts ask the agents to
  state these facts. The tools give them in a one-line header summary from the
  metadata database (`facts()` in `src/rag/documents.py`), not in a chunk text, and
  RAGAS judges an answer against the chunk and web texts the turn read (Section 1.2).

The tables below are rendered from the run report by `src.eval.render`, and a test
fails if they drift from it. Every answer, the response as scored, every context, and
every judge score are in `evaluation/m9/ragas_final_run_20261029_samples.json`.

<!-- BEGIN m9a-results (rendered by src.eval.render; do not edit) -->

Report: `planning/evidence/m9-ragas-final-run-20261029.json` (questions SHA-256 `20995cfb698a...`, commit `52afd05a6ead`, worktree dirty: False; passed: True; spent $20.5692 of a $30.0000 cap, within cap: True, largest single call $0.0713; Tavily calls: 13).

#### RAGAS, routed configuration (the production routing)

| Metric | Judge | Mean | n | Conservative mean | NaN IDs | Failed or not scored IDs |
| --- | --- | --- | --- | --- | --- | --- |
| faithfulness | Cross-provider (headline) | 0.908 | 25 | 0.908 | none | none |
| faithfulness | Anthropic judge | 0.908 | 25 | 0.908 | none | none |
| faithfulness | OpenAI judge (self-judged 25) | 0.922 | 25 | 0.922 | none | none |
| answer relevance | Cross-provider (headline) | 0.826 | 25 | 0.826 | none | none |
| answer relevance | Anthropic judge | 0.826 | 25 | 0.826 | none | none |
| answer relevance | OpenAI judge (self-judged 25) | 0.804 | 25 | 0.804 | none | none |
| context precision | Cross-provider (headline) | 0.789 | 25 | 0.789 | none | none |
| context precision | Anthropic judge | 0.789 | 25 | 0.789 | none | none |
| context precision | OpenAI judge (self-judged 25) | 0.926 | 25 | 0.926 | none | none |
| context recall | Cross-provider (headline) | 0.911 | 25 | 0.911 | none | none |
| context recall | Anthropic judge | 0.911 | 25 | 0.911 | none | none |
| context recall | OpenAI judge (self-judged 25) | 0.903 | 25 | 0.903 | none | none |

- Refusals: 0 (none). Faithfulness without refusals, cross-provider: 0.908 (n = 25).
- Partial refusals (a cited answer that declines one part): none.
- Failed samples: 0. Fallback answers: none. Partial answers (with Notes): none.
- Final answer written by: openai 25. Headline judges used: anthropic 25.

#### By question type (routed, cross-provider)

| Question type | Questions | faithfulness | answer relevance | context precision | context recall |
| --- | --- | --- | --- | --- | --- |
| fact | 11 | 0.911 | 0.816 | 0.773 | 0.970 |
| multi | 5 | 0.877 | 0.829 | 0.693 | 0.783 |
| rationale | 5 | 1.000 | 0.877 | 0.891 | 1.000 |
| summary | 4 | 0.825 | 0.783 | 0.826 | 0.800 |

#### Quality by configuration

| Configuration | Judge | faithfulness | answer relevance | context precision | context recall |
| --- | --- | --- | --- | --- | --- |
| `routed` | Cross-provider (headline) | 0.908 (n 25/25; cons. 0.908) | 0.826 (n 25/25; cons. 0.826) | 0.789 (n 25/25; cons. 0.789) | 0.911 (n 25/25; cons. 0.911) |
| `routed` | Anthropic judge | 0.908 (n 25/25; cons. 0.908) | 0.826 (n 25/25; cons. 0.826) | 0.789 (n 25/25; cons. 0.789) | 0.911 (n 25/25; cons. 0.911) |
| `routed` | OpenAI judge (self-judged 25) | 0.922 (n 25/25; cons. 0.922) | 0.804 (n 25/25; cons. 0.804) | 0.926 (n 25/25; cons. 0.926) | 0.903 (n 25/25; cons. 0.903) |
| `forced-openai` | Cross-provider (headline) | 0.914 (n 25/25; cons. 0.914) | 0.821 (n 25/25; cons. 0.821) | 0.735 (n 25/25; cons. 0.735) | 0.911 (n 25/25; cons. 0.911) |
| `forced-openai` | Anthropic judge | 0.914 (n 25/25; cons. 0.914) | 0.821 (n 25/25; cons. 0.821) | 0.735 (n 25/25; cons. 0.735) | 0.911 (n 25/25; cons. 0.911) |
| `forced-openai` | OpenAI judge (self-judged 25) | 0.943 (n 25/25; cons. 0.943) | 0.803 (n 25/25; cons. 0.803) | 0.909 (n 25/25; cons. 0.909) | 0.925 (n 25/25; cons. 0.925) |
| `forced-anthropic` | Cross-provider (headline) | 0.906 (n 25/25; cons. 0.906) | 0.770 (n 25/25; cons. 0.770) | 0.926 (n 25/25; cons. 0.926) | 0.888 (n 25/25; cons. 0.888) |
| `forced-anthropic` | Anthropic judge (self-judged 25) | 0.890 (n 25/25; cons. 0.890) | 0.778 (n 25/25; cons. 0.778) | 0.777 (n 25/25; cons. 0.777) | 0.893 (n 25/25; cons. 0.893) |
| `forced-anthropic` | OpenAI judge | 0.906 (n 25/25; cons. 0.906) | 0.770 (n 25/25; cons. 0.770) | 0.926 (n 25/25; cons. 0.926) | 0.888 (n 25/25; cons. 0.888) |
| `forced-google` | Cross-provider (headline) | 0.831 (n 25/25; cons. 0.831) | 0.832 (n 25/25; cons. 0.832) | 0.782 (n 25/25; cons. 0.782) | 0.877 (n 25/25; cons. 0.877) |
| `forced-google` | Anthropic judge | 0.831 (n 25/25; cons. 0.831) | 0.832 (n 25/25; cons. 0.832) | 0.782 (n 25/25; cons. 0.782) | 0.877 (n 25/25; cons. 0.877) |
| `forced-google` | OpenAI judge | 0.841 (n 25/25; cons. 0.841) | 0.820 (n 25/25; cons. 0.820) | 0.920 (n 25/25; cons. 0.920) | 0.867 (n 25/25; cons. 0.867) |

Each cell: the mean over finite scores (n of the questions), then the conservative mean, which counts NaN, failed, and not-scored questions as 0.

#### Cost and local latency by configuration

| Configuration | Answered | Refusals | Cost per query (mean) | Cost per query (max) | Turn s p50 | Turn s p95 | First token s p50 | Section hit rate | Contexts per answer | Failed provider attempts |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `routed` | 25/25 | 0 | $0.0234 | $0.0789 | 14.4 | 23.2 | 13.0 | 1.00 | 7.8 | none |
| `forced-openai` | 25/25 | 0 | $0.0306 | $0.0894 | 13.0 | 23.3 | 11.9 | 1.00 | 8.6 | none |
| `forced-anthropic` | 25/25 | 0 | $0.0545 | $0.1205 | 19.8 | 30.2 | 15.7 | 1.00 | 8.7 | none |
| `forced-google` | 25/25 | 0 | $0.0108 | $0.0221 | 17.3 | 34.2 | 14.5 | 1.00 | 7.4 | google:timeout 1 |

#### Cost and time per call site

| Configuration | Call site | Calls | Answered by | Cost per call | Call s p50 |
| --- | --- | --- | --- | --- | --- |
| `routed` | `finalize` | 25 | openai 25 | $0.0035 | 2.0 |
| `routed` | `research_synthesis` | 57 | openai 57 | $0.0079 | 2.9 |
| `routed` | `supervisor` | 50 | google 50 | $0.0009 | 2.7 |
| `forced-openai` | `finalize` | 25 | openai 25 | $0.0036 | 2.0 |
| `forced-openai` | `research_synthesis` | 63 | openai 63 | $0.0086 | 2.7 |
| `forced-openai` | `supervisor` | 50 | openai 50 | $0.0027 | 2.1 |
| `forced-anthropic` | `finalize` | 25 | anthropic 25 | $0.0133 | 5.5 |
| `forced-anthropic` | `research_synthesis` | 52 | anthropic 52 | $0.0148 | 3.2 |
| `forced-anthropic` | `supervisor` | 51 | anthropic 51 | $0.0051 | 2.3 |
| `forced-google` | `finalize` | 25 | google 25 | $0.0023 | 3.9 |
| `forced-google` | `research_synthesis` | 59 | google 58 | $0.0026 | 2.3 |
| `forced-google` | `summary` | 2 | google 2 | $0.0052 | 1.8 |
| `forced-google` | `supervisor` | 51 | google 51 | $0.0010 | 2.4 |

#### Routing in the routed configuration

| Rule (first attempt) | Route decisions |
| --- | --- |
| `data_sql.escalate` | 0 |
| `data_sql.fast` | 0 |
| `finalize.complex_direct` | 0 |
| `finalize.direct` | 0 |
| `finalize.integrate` | 25 |
| `finalize.long_context` | 0 |
| `research.grounded` | 57 |
| `research.long_context` | 0 |
| `summary.long_context` | 0 |
| `supervisor.fast` | 50 |

- Successful calls by provider: google 50, openai 82.
- Fallback decisions: 0.
- Rules that never fired: `data_sql.escalate`, `data_sql.fast`, `research.long_context`, `summary.long_context`, `finalize.long_context`, `finalize.complex_direct`, `finalize.direct`.

<!-- END m9a-results -->

## 2. Comparison across the routed providers

- **Configurations.** `routed` is the production routing. `forced-openai`,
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
| `routed` (production routing) | 0.908 | 0.826 | 0.789 | 0.911 | $0.0234 | 14.4 |
| `forced-openai` | 0.914 | 0.821 | 0.735 | 0.911 | $0.0306 | 13.0 |
| `forced-anthropic` | 0.906 | 0.770 | 0.926 | 0.888 | $0.0545 | 19.8 |
| `forced-google` | 0.831 | 0.832 | 0.782 | 0.877 | $0.0108 | 17.3 |

Quality columns are the cross-provider headline. For `forced-anthropic` that is the
OpenAI judge (the answers are Anthropic's), and the OpenAI judge rates context
precision higher in every configuration, so that column is not comparable across
rows; under the same Anthropic judge `forced-anthropic` scores 0.777.

- The routed system matches an all-OpenAI system within about 0.01 on faithfulness,
  answer relevance, and context recall, scores 0.054 higher on context precision, and
  costs about 24 percent less per query, because the supervisor's calls run on
  Gemini.
- An all-Anthropic system has about the same faithfulness as the routed system but
  the lowest answer relevance, at about 2.3 times the routed cost per query.
- An all-Gemini system is the cheapest (less than half the routed cost) but has the
  lowest faithfulness, by about 0.08, and the lowest context recall. Its answer
  relevance is the highest by 0.006, and its context precision under the Anthropic
  judge is close to the routed system's. One of its Gemini attempts timed out; all 25
  questions were still answered.
- Latency here is local, with all four configurations running at once. Latency on
  the deployed service is in Section 4.

## 3. Routing exercised in real turns

### 3.1 The RAGAS run (local)

From the routed configuration of the final-build run only (forced-provider runs are
not counted; table in Section 1.5):

- 132 successful calls: Gemini 50 (`supervisor.fast`) and OpenAI 82
  (`research.grounded` 57, `finalize.integrate` 25). There were no fallbacks.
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

### 3.2 Live turns on the deployed service

Every routed live turn on record counts here: the M9b run of the frozen set, held-out
suite B, and M8's other live checks, concurrent turns, and cold samples, 71 turns in
all (the table "Routing in live turns" at the end of Section 4).

- Each configured provider handles a share of normal live calls: Google answered 153
  calls, OpenAI 177, and Anthropic 39. Every one of the 369 model attempts succeeded
  on the provider its rule chose; none was a fallback.
- Anthropic's calls come from `summary.long_context` (summaries of PEPs and web pages)
  and `research.long_context` (research whose sources pass the long-context
  threshold). In the frozen set alone, as in the RAGAS run, every question went to the
  Research Agent, so Anthropic answered none of those turns.
- Eight of the ten rules fired. `data_sql.escalate` and `finalize.long_context` never
  fired live. Each is covered by a forced-signal offline test: `data_sql.escalate` by
  `tests/app/test_data_agent_sql_safety.py` (a failing SQL attempt escalates the Data
  Agent's next call) and `tests/app/test_graph_e2e.py`, and `finalize.long_context`
  by `tests/app/test_router_rules.py` (agent results above the long-context
  threshold).

### 3.3 Known limitation: a compound question can stay with one agent

Held-out suite B (`planning/evidence/m8-heldout-suite-b-live-20261028T111329Z.json`)
was written independently and run once on the deployed service (revision
`csci599-a2-00002-ngw`, the same image; USD 0.959 including its judge). It passed 11 of
12 cases and 42 of 43 criteria, with no inconclusive case and no system error. The
suite passes only when every case passes, so it is recorded as failed (T-LIVE-03,
live).

- The one failure is B05, a compound question. Its criterion B05-c1 requires two or
  more specialized agents in the turn; the supervisor sent the question to the
  Research Agent only and then finished. The answer met B05's other three criteria
  (corpus and web sources, chunk and web citations, and the content check).
- Compound routing works in other live turns. In M8's full run
  (`planning/evidence/m8-live-full-20261028.json`), `web-compound-two-agents` ran the
  Research Agent and then the Summary Agent, and `compound-data-research` ran the
  Data Agent and then the Research Agent.
- The weakness (items G2 and G24 of
  `planning/evidence/rubric-gap-audit-d528e58-20261027.md`): the supervisor can
  judge one agent's result sufficient for a question with two parts and finish, so
  such a question may be answered by one agent alone.
- The owner decided on 2026-10-28 to record and disclose this result without a fix
  (`planning/prompts/2026-10-28T113456Z-m8-suite-b-b05-record-and-disclose.md`).
  Fixing it would turn suite B into regression evidence and need a fresh,
  independently written suite.

## 4. Latency

All figures are from the deployed service, `https://csci599-a2-ir4mkrsy5a-wl.a.run.app`
(us-west2, 1 vCPU, 2 GiB, CPU always allocated, up to 10 requests per instance),
running the image `sha256:4bed118e...` throughout
(`planning/evidence/m8-batch-b-deploy-record-20261028.json`).
`src/eval/live_latency.py` measures each turn in two ways:

- **Client times**, on the measuring machine's clock: response headers (TTFB), the
  first answer token (TTFT), and the `done` frame (total).
- **Server times**, from the turn's own trace frames: the total; retrieval (the
  retriever's own timing: query embedding, vector and lexical search, fusion); LLM
  calls (every model attempt); web search and extract (Tavily calls); and everything
  else (orchestration, prompt building, loading and saving the conversation). The
  server TTFT is when the final-answer call's answering attempt started plus its time
  to first text.

### 4.1 Warm latency (representative)

The M9b run sent the 25 frozen-set questions one at a time, each in a new session, on
2026-10-28 from 11:25Z to 11:33Z. The service has kept one instance warm since the
owner's decision of 11:09:56Z (minimum instances 1, for grading), so these are warm,
steady-state figures:

- TTFT p50 14.4 s (p90 20.3 s); total p50 16.5 s (p90 22.7 s).
- LLM calls take 92.6 percent of the server time, retrieval 3.8 percent (p50 0.51 s
  per turn), web search 2.7 percent, and everything else about 1 percent.
- The network and streaming add about 0.1 s: client and server TTFT differ by
  0.10 s at p50.

**Why the TTFT is close to the total.** Only the final answer streams. Before its
first token a turn runs the supervisor (Gemini, p50 5.0 s for its two calls), the
agent's tool loop (Research, p50 7.7 s of model time plus retrieval), and then the
final-answer call. That call's own first text arrives 0.97 s after it starts (p50),
and the rest of the answer streams in about 1.5 s (p50). The handout's reference warm
TTFT is 1.5 to 2 s; this system's warm TTFT is 14.4 s (p50), because the supervisor and
agent calls run before the only streamed call.

Other live turns on the same image (tables below):

- Held-out suite B (12 cases, 16 turns, revision 00002-ngw; 11 of 12 cases passed,
  Section 3.3): TTFT p50 11.7 s, total p50 12.4 s; small talk 3.4 s, a compound
  question 65.2 s.
- M8's other checks (corpus, web, summary, data, compound, greeting): TTFT p50
  24.4 s; web questions are the slowest (a compound web question took 96.8 s).
- Ten concurrent summary turns all completed: TTFT p50 10.3 s, total
  p50 11.1 s.

### 4.2 Cold start

M8's cold-start record (`planning/evidence/m8-live-cold-20261028.json`, T-LIVE-06)
woke the service from zero instances once by each entry path:

- **Chat request first** (a corpus question to a sleeping service): the response
  headers took 10.3 s while the new instance started, then the first token arrived
  at 27.4 s and the answer finished at 28.5 s. The warm TTFT of the frozen set's
  corpus questions is 14.4 s (p50).
- **Page first** (a browser opening the URL): the page took 5.8 s while the instance
  started. The web question asked next ran on the started instance (TTFT 46.4 s, like
  the warm web questions of M8's checks).

These are single samples; the handout's reference cold TTFT is 20 to 25 s. With
one instance kept warm, graders should see the warm figures; keeping it costs about
USD 2.28 a day (`docs/cost_analysis.md`).

### 4.3 Tables

<!-- BEGIN m9b-live (rendered by src.eval.live_render; do not edit) -->

Live run: `planning/evidence/m9b-live-gap-run-20261028T112531Z.json` (questions SHA-256 `20995cfb698a...`, 25 of 25 turns completed, passed: True; spent $0.6567 of a $1.5000 cap; instance replaced during the run: False; `/health` before the run took 0.11 s).

Kept live records: `planning/evidence/m9b-live-records-summary-20261028.json`, a summary of these M8 records: `m8-live-smoke-settings-20261028.json`, `m8-live-full-20261028.json`, `m8-live-durable-phase1-20261028.json`, `m8-live-durable-phase2-20261028.json`, `m8-live-cold-20261028.json`, `m8-heldout-suite-b-live-20261028T111329Z.json`. The summary recorded where it read them: `a2/m8-cloud-run at d7197f8, assignment2/planning/evidence/ (read with git show; not merged)`; they were merged with M8 (PR #36) and are now in `planning/evidence/`.

#### Warm steady-state latency: the frozen set, one turn at a time

| Measure | n | p50 | p90 | mean | min | max |
| --- | --- | --- | --- | --- | --- | --- |
| Time to first token, client (s) | 25 | 14.42 | 20.31 | 16.34 | 10.48 | 40.17 |
| Total, client (s) | 25 | 16.50 | 22.75 | 17.96 | 11.57 | 41.19 |
| Time to first token, server (s) | 25 | 14.32 | 20.21 | 16.23 | 10.39 | 40.03 |
| Total, server (s) | 25 | 16.41 | 22.66 | 17.86 | 11.43 | 41.05 |
| LLM calls (s) | 25 | 15.38 | 21.44 | 16.54 | 10.57 | 38.48 |
| Retrieval (ms) | 25 | 513 | 1219 | 679 | 224 | 2236 |
| Web search and extract (s) | 25 | 0.00 | 2.68 | 0.48 | 0.00 | 3.49 |
| Everything else (s) | 25 | 0.22 | 0.32 | 0.15 | -0.30 | 1.10 |

Share of the summed server time of 25 turns: LLM calls 92.6%, retrieval 3.8%, web 2.7%, other tools 0.0%, everything else 0.9%. Tool calls of one agent round run at once, so the parts can add up to more than the total and the remainder can be negative.

| Question type | n | TTFT p50 (s) | Total p50 (s) | LLM p50 (s) | Retrieval p50 (ms) | Cost mean |
| --- | --- | --- | --- | --- | --- | --- |
| fact | 11 | 15.84 | 16.94 | 14.50 | 442 | $0.0248 |
| multi | 5 | 14.24 | 16.28 | 15.38 | 1035 | $0.0332 |
| rationale | 5 | 11.82 | 14.40 | 12.91 | 293 | $0.0228 |
| summary | 4 | 15.09 | 17.25 | 16.51 | 352 | $0.0261 |

#### Held-out suite B on the deployed service, one turn at a time

| Measure | n | p50 | p90 | mean | min | max |
| --- | --- | --- | --- | --- | --- | --- |
| Time to first token, client (s) | 16 | 11.73 | 32.28 | 16.59 | 2.54 | 63.34 |
| Total, client (s) | 16 | 12.42 | 34.24 | 17.50 | 3.41 | 65.20 |
| Time to first token, server (s) | 16 | 11.70 | 32.25 | 16.55 | 2.50 | 63.30 |
| Total, server (s) | 16 | 12.39 | 34.21 | 17.46 | 3.34 | 65.15 |
| LLM calls (s) | 16 | 11.01 | 33.91 | 16.07 | 3.06 | 54.34 |
| Retrieval (ms) | 16 | 0 | 823 | 290 | 0 | 1345 |
| Web search and extract (s) | 16 | 0.00 | 3.16 | 1.59 | 0.00 | 19.08 |
| Everything else (s) | 16 | 0.27 | 0.40 | -0.48 | -9.24 | 0.49 |

Share of the summed server time of 16 turns: LLM calls 92.0%, retrieval 1.7%, web 9.1%, other tools 0.0%, everything else -2.8%. Tool calls of one agent round run at once, so the parts can add up to more than the total and the remainder can be negative.

| Category | n | TTFT p50 (s) | Total p50 (s) | LLM p50 (s) | Retrieval p50 (ms) | Cost mean |
| --- | --- | --- | --- | --- | --- | --- |
| adversarial | 2 | 9.54 | 9.90 | 9.38 | 246 | $0.0073 |
| ambiguous | 1 | 42.23 | 44.01 | 43.64 | 0 | $0.1599 |
| compound | 1 | 63.34 | 65.20 | 54.34 | 959 | $0.1054 |
| corpus | 1 | 9.97 | 10.65 | 9.48 | 651 | $0.0127 |
| data | 1 | 18.08 | 20.05 | 19.72 | 0 | $0.0181 |
| follow_up | 5 | 12.00 | 12.67 | 12.20 | 298 | $0.0138 |
| other | 1 | 4.75 | 5.07 | 4.78 | 0 | $0.0014 |
| out_of_scope | 1 | 6.06 | 6.63 | 6.35 | 0 | $0.0015 |
| small_talk | 1 | 2.54 | 3.41 | 3.06 | 0 | $0.0020 |
| summary | 1 | 22.33 | 24.47 | 24.17 | 0 | $0.0373 |
| web | 1 | 14.11 | 14.63 | 11.01 | 0 | $0.0215 |

#### Other live turns kept by M8 (client times and model time only)

| Measure | n | p50 | p90 | mean | min | max |
| --- | --- | --- | --- | --- | --- | --- |
| Time to first token, client (s) | 18 | 24.44 | 47.15 | 25.45 | 3.65 | 91.11 |
| Total, client (s) | 18 | 25.91 | 48.47 | 27.54 | 4.10 | 96.85 |
| LLM calls (s) | 18 | 23.60 | 37.68 | 22.80 | 3.87 | 75.29 |

| Query | n | TTFT p50 (s) | Total p50 (s) | LLM p50 (s) | Retrieval p50 (ms) | Cost mean |
| --- | --- | --- | --- | --- | --- | --- |
| ambiguous-short | 1 | 25.50 | 27.44 | 25.39 | - | $0.0516 |
| compound-data-research | 1 | 45.55 | 46.26 | 28.72 | - | $0.0808 |
| data-count | 1 | 10.53 | 10.88 | 10.60 | - | $0.0057 |
| doc-summary | 1 | 32.81 | 36.16 | 35.89 | - | $0.1501 |
| durable-followup | 1 | 5.77 | 6.07 | 5.52 | - | $0.0010 |
| durable-turn1 | 1 | 4.55 | 5.06 | 4.74 | - | $0.0013 |
| general-knowledge | 1 | 10.97 | 11.37 | 8.76 | - | $0.0131 |
| greeting | 1 | 3.69 | 4.75 | 4.51 | - | $0.0013 |
| rag-docstring | 2 | 19.03 | 20.05 | 18.45 | - | $0.0193 |
| reset-new-session | 1 | 3.65 | 4.10 | 3.87 | - | $0.0010 |
| smoke-summary | 1 | 10.80 | 12.48 | 11.89 | - | $0.0220 |
| web-compound-two-agents | 1 | 91.11 | 96.85 | 75.29 | - | $0.4194 |
| web-current | 2 | 46.40 | 48.95 | 36.17 | - | $0.1386 |
| web-summary-council | 1 | 25.72 | 29.49 | 24.90 | - | $0.0546 |
| web-summary-free-threading | 1 | 28.17 | 33.54 | 30.61 | - | $0.0554 |
| web-summary-pypi | 1 | 28.45 | 33.31 | 30.42 | - | $0.0657 |

#### Ten concurrent turns kept by M8

| Measure | n | p50 | p90 | mean | min | max |
| --- | --- | --- | --- | --- | --- | --- |
| Time to first token, client (s) | 10 | 10.30 | 11.73 | 10.32 | 8.52 | 12.93 |
| Total, client (s) | 10 | 11.10 | 12.52 | 11.17 | 9.38 | 13.81 |
| LLM calls (s) | 10 | 10.65 | 12.10 | 10.78 | 9.13 | 13.41 |

#### Cold start (minimum instances 0, one sample per entry path)

| First request | New instance | Page load (s) | TTFB (s) | TTFT (s) | Total (s) | Question | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| get-first | True | 5.78 | 0.15 | 46.39 | 48.45 | web | $0.1031 |
| post-first | True | - | 10.28 | 27.40 | 28.52 | corpus | $0.0124 |

#### Cost per query on the deployed service (provider-priced token usage)

Frozen set:

| Turns | mean | p50 | p90 | min | max |
| --- | --- | --- | --- | --- | --- |
| 25 | $0.0263 | $0.0215 | $0.0445 | $0.0149 | $0.0589 |

| Role | Cost per query | Share | Model time p50 in turns it ran (s) |
| --- | --- | --- | --- |
| finalize | $0.00351 | 13.4% | 2.23 |
| research | $0.02088 | 79.5% | 7.69 |
| supervisor | $0.00188 | 7.2% | 4.99 |

| Provider/model | Attempts | Input tokens | Cached input | Output | Reasoning | Cost |
| --- | --- | --- | --- | --- | --- | --- |
| `google/gemini-3.8-flash` | 50 | 37,270 | 0 | 5,080 | 933 | $0.0470 |
| `openai/gpt-6-sol` | 88 | 191,274 | 0 | 14,195 | 3,160 | $0.6097 |

Tavily calls in 25 turns: `tavily_search` 4. They are not in the token cost: a search costs 1 credit (basic) or 2 (advanced) and an extract 1 or 2 per five URLs, within the free 1,000 credits a month, then USD 0.008 per credit.

Held-out suite B:

| Turns | mean | p50 | p90 | min | max |
| --- | --- | --- | --- | --- | --- |
| 16 | $0.0277 | $0.0129 | $0.0714 | $0.0014 | $0.1599 |

| Role | Cost per query | Share | Model time p50 in turns it ran (s) |
| --- | --- | --- | --- |
| data | $0.00082 | 2.9% | 7.07 |
| finalize | $0.00317 | 11.4% | 1.51 |
| research | $0.01151 | 41.5% | 5.52 |
| summary | $0.01068 | 38.6% | 24.79 |
| supervisor | $0.00153 | 5.5% | 4.67 |

Tavily calls in 16 turns: `tavily_extract` 1, `tavily_search` 6. They are not in the token cost: a search costs 1 credit (basic) or 2 (advanced) and an extract 1 or 2 per five URLs, within the free 1,000 credits a month, then USD 0.008 per credit.

Other live turns kept by M8:

| Turns | mean | p50 | p90 | min | max |
| --- | --- | --- | --- | --- | --- |
| 18 | $0.0688 | $0.0369 | $0.1538 | $0.0010 | $0.4194 |

| Role | Cost per query | Share | Model time p50 in turns it ran (s) |
| --- | --- | --- | --- |
| data | $0.00031 | 0.4% | 3.82 |
| finalize | $0.00550 | 8.0% | 2.72 |
| research | $0.03168 | 46.0% | 16.11 |
| summary | $0.02963 | 43.0% | 16.59 |
| supervisor | $0.00171 | 2.5% | 4.73 |

Tavily calls in 18 turns: `tavily_extract` 6, `tavily_search` 31. They are not in the token cost: a search costs 1 credit (basic) or 2 (advanced) and an extract 1 or 2 per five URLs, within the free 1,000 credits a month, then USD 0.008 per credit.

#### Routing in live turns (answered calls by provider)

| Run | Turns | Google | OpenAI | Anthropic |
| --- | --- | --- | --- | --- |
| Frozen set (this run) | 25 | 50 | 88 | 0 |
| Held-out suite B | 16 | 37 | 32 | 4 |
| Other M8 turns | 18 | 42 | 39 | 15 |
| Concurrent M8 turns | 10 | 20 | 10 | 20 |
| Cold samples | 2 | 4 | 8 | 0 |
| All live turns | 71 | 153 | 177 | 39 |

Route events by rule, all live turns: `data_sql.fast` 10, `finalize.complex_direct` 1, `finalize.direct` 7, `finalize.integrate` 63, `research.grounded` 113, `research.long_context` 2, `summary.long_context` 37, `supervisor.fast` 136.

Rules that never fired live: `data_sql.escalate`, `finalize.long_context`.

<!-- END m9b-live -->

## 5. Cost per query

Cost per query is provider-reported token usage in the live traces times the dated
prices in `src/llm/pricing.py` (re-verified on 2026-10-28,
`planning/evidence/m9b-pricing-verification-20261028.json`); the server prices every
model attempt as it ends. The tables are in Section 4.3.

- **Frozen set** (corpus questions): mean USD 0.0263, p50 USD 0.0215, highest
  USD 0.0589. The Research Agent's OpenAI calls are 79.5 percent of it, the final
  answer 13.4 percent, and the supervisor's Gemini calls 7.2 percent.
- **Held-out suite B** (mixed requests): mean USD 0.0277, p50 USD 0.0129, highest
  USD 0.1599.
- **M8's other checks** (more web and summary requests): mean USD 0.0688, p50
  USD 0.0369, highest USD 0.4194 (a compound web question with two agents and eleven
  Tavily calls).
- The same 25 questions cost USD 0.0234 per question in the local RAGAS run on the
  final build and USD 0.0263 live.

These are estimates from token counts, which the handout allows; they are not yet
reconciled with provider bills. Query embeddings, Tavily credits, Cloud Run, and
Firestore are in `docs/cost_analysis.md`; the models dominate.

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

The live latency and cost figures (Sections 3.2, 4, and 5):

```sh
uv run --frozen python -m src.eval.live_latency --plan \
    --questions evaluation/m9/ragas_questions_v2.json \
    --freeze-record planning/evidence/m9a-ragas-set-freeze-v2-20261028.json
uv run --frozen python -m src.eval.live_latency --online --url <deployed URL> \
    --questions evaluation/m9/ragas_questions_v2.json \
    --freeze-record planning/evidence/m9a-ragas-set-freeze-v2-20261028.json \
    --max-usd <cap> --report <fresh path>
uv run --frozen python -m src.eval.live_latency --from-records <live reports...> \
    --source-ref <where they were read> --report <fresh path>
uv run --frozen python -m src.eval.live_render <live run report> <records summary>
```

`--online` sends real chat turns to the deployed service, which spends provider
credit; `--from-records` and `live_render` make no network call.
