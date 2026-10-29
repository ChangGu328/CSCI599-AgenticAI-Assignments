# Cost Analysis

This file follows the instructor's measurement method (`docs/cost_analysis.md` of
the handout): for each verification pass it records the provider and exact model,
the tokens, the price used, embedding cost, Tavily usage, a Cloud Run compute
estimate, and persistence cost. Every price below was re-read from the provider's
official page on **2026-10-28**
(`planning/evidence/m9b-pricing-verification-20261028.json`); prices change, so the
date is part of every figure. Model costs are estimated from provider-reported token
counts; they are not yet reconciled with provider bills.

## Routing configuration (deployed)

Each call site picks a tier by rule; each tier has a primary provider and a fixed
fallback order (`src/llm/catalog.py`, `src/llm/rules.py`).

| Role | Rules (tier) | Primary provider and model |
| --- | --- | --- |
| Supervisor | `supervisor.fast` (fast) | Google `gemini-3.8-flash` |
| Research | `research.grounded` (reasoning); `research.long_context` (long context) | OpenAI `gpt-6-sol`; Anthropic `claude-sonnet-5-5` |
| Summary | `summary.long_context` (long context) | Anthropic `claude-sonnet-5-5` |
| Data | `data_sql.fast` (fast); `data_sql.escalate` (reasoning) | Google `gemini-3.8-flash`; OpenAI `gpt-6-sol` |
| Final answer | `finalize.direct` (fast); `finalize.integrate`, `finalize.complex_direct` (reasoning); `finalize.long_context` (long context) | Google; OpenAI; Anthropic |
| RAGAS judges (evaluation only) | one per provider, cross-provider headline | Anthropic `claude-sonnet-5-5`, OpenAI `gpt-6-sol` |
| Embedding | corpus ingestion and every query | OpenAI `text-embedding-3-small` |

Fallback orders: fast Google, OpenAI, Anthropic; reasoning OpenAI, Anthropic,
Google; long context Anthropic, OpenAI, Google.

## Prices used (read 2026-10-28)

| Item | Price | Source |
| --- | --- | --- |
| `gpt-6-sol` | USD 2.00 input, 0.20 cached input, 10.00 output per 1M tokens (above 272K input: 4.00, 0.40, 15.00) | developers.openai.com/api/docs/pricing |
| `claude-sonnet-5-5` | USD 2.00 input, 2.50 cache write (5 min), 0.10 cache hit, 10.00 output per 1M tokens | platform.claude.com/docs/en/about-claude/pricing |
| `gemini-3.8-flash` | USD 0.75 input, 0.075 cached, 3.75 output per 1M tokens through 2026-12-31 (1.50, 0.15, 7.50 from 2027-01-01) | ai.google.dev/gemini-api/docs/pricing |
| `text-embedding-3-small` | USD 0.02 per 1M tokens | developers.openai.com/api/docs/pricing |
| Cloud Run, us-west2 (Tier 2), instance-based billing | USD 0.0000216 per vCPU-second, 0.0000024 per GiB-second; free each month: 240,000 vCPU-seconds and 450,000 GiB-seconds, applied as a discount at Tier 1 prices | cloud.google.com/run/pricing |
| Firestore `(default)`, us-west2 | USD 0.036 reads, 0.108 writes, 0.012 deletes and TTL deletes per 100,000 documents; free each day: 50,000 reads, 20,000 writes, 20,000 deletes, 1 GiB stored | cloud.google.com/firestore/pricing |
| Tavily | search 1 credit (basic) or 2 (advanced); extract 1 or 2 credits per 5 URLs; free plan 1,000 credits a month; then USD 0.008 per credit | docs.tavily.com/documentation/api-credits |

The model rates equal the dated table in `src/llm/pricing.py`, which the server uses
to price every model attempt as it ends; the traces carry that cost.

## What one verification pass recorded

### 1-3. Provider, model, tokens, and price per query

The live traces record every model attempt with its provider, exact model, token
usage, and priced cost. The tables, with tokens by provider and model, are in
`docs/evaluation.md` Section 4.3:

- **Frozen RAGAS set, live** (25 corpus questions, one turn at a time, M9b run of
  2026-10-28, `planning/evidence/m9b-live-gap-run-20261028T112531Z.json`): mean
  USD 0.0263 per query, median USD 0.0215, highest USD 0.0589. By role per query:
  research USD 0.0209 (OpenAI `gpt-6-sol`), final answer 0.0035 (OpenAI),
  supervisor 0.0019 (Gemini). Tokens: OpenAI 191,274 input and 14,195 output in 88
  attempts (USD 0.61); Gemini 37,270 input and 5,080 output in 50 attempts
  (USD 0.05).
- **Held-out suite B, live** (12 cases, 16 turns of mixed requests): mean
  USD 0.0277 per query, median USD 0.0129, highest USD 0.1599.
- **M8's other live checks** (18 turns: corpus, web, summary, data, compound,
  greeting, general knowledge, follow-up; summarized in
  `planning/evidence/m9b-live-records-summary-20261028.json`): mean USD 0.0688 per
  query, median USD 0.0369, highest USD 0.4194 (a compound web question that ran
  two agents, eleven Tavily calls, and long Anthropic summaries). By role per
  query: research USD 0.0317, summary 0.0296, final answer 0.0055, supervisor
  0.0017, data 0.0003.
- **Ten concurrent summary turns kept by M8:** mean USD 0.0204 per query.
- **RAGAS run on the final build, local** (`routed`, the same 25 questions,
  2026-10-29): mean USD 0.0234 per question (Section 2 of `docs/evaluation.md`).

What drives the cost: the Research and Summary agents' calls with long source context
(Anthropic's long-context tier for summaries, OpenAI's reasoning tier for grounded
research). The supervisor runs on the fast tier and costs about USD 0.002 a turn.

### 4. Embeddings

- Corpus ingestion (one time, M2), the deployed 1,600/200 build: 3,471,132 tokens
  billed, USD 0.0694 (`planning/evidence/m2-ingest-build-1600-200-20261025.json`).
- Each `search_corpus` call embeds one query of a few dozen tokens: about
  USD 0.000001 per query, negligible.

### 5. Tavily

Corpus questions rarely search the web (13 Tavily calls in the 100 turns of the RAGAS
run on the final build). Web, current-events, and compound questions make one to eleven calls each
(M8's full live group: 30 calls in 22 turns). Each call costs 1 or 2 credits. On the
free plan that stays within 1,000 credits a month; at the paid rate a web question
with 2 to 11 calls would add USD 0.016 to about 0.18, comparable to its model
cost.

### 6. Cloud Run compute

The service runs with 1 vCPU and 2 GiB, CPU always allocated (instance-based
billing), at most 3 instances, 10 requests per instance at once (read back by M8:
`planning/evidence/m8-live-smoke-settings-20261028.json`). It was deployed with at
least 0 instances; since the owner's decision of 2026-10-28T11:09:56Z it keeps one
instance warm for grading (`planning/evidence/m8-settled-service-20261028.json`),
and the owner sets the minimum back to 0 after grading.
Instance-based billing charges the whole life of an instance, from start to
termination, with a minimum of one minute, and Cloud Run "might keep instances idle"
up to 15 minutes after their last request
(docs.cloud.google.com/run/docs/about-instance-autoscaling).

- One instance costs 1 x 0.0000216 + 2 x 0.0000024 = USD 0.0000264 per second, or
  USD 0.095 per hour.
- An isolated query that wakes an idle service pays for the start, the turn, and up
  to 15 minutes of idle time: at most about USD 0.025.
- When queries arrive back to back, each pays only its own time: about USD 0.0008
  for a 30-second turn, and about USD 0.00003 for each of ten concurrent 11-second
  turns sharing one instance.
- The free tier is worth USD 5.22 a month (240,000 x 0.000018 + 450,000 x 0.000002
  at Tier 1 prices), which covers about 55 instance-hours at the us-west2 rate.
- Keeping one instance warm is billed for every second it runs: about USD 2.28 a
  day (86,400 x 0.0000264), so the free tier covers a little over two days of it.
  This is the largest infrastructure cost while the minimum is 1; per query it
  depends only on how many queries arrive while the instance is kept.

### 7. Persistence (Firestore)

A turn loads the conversation's latest checkpoint once and saves one checkpoint at
its end (`src/graph/runner.py`, durability `exit`). The state has 16 channels, so a
save writes at most a thread document, a checkpoint, and 16 channel values, plus its
pending writes. This was not counted on the live database; from the design, a bound
of 60 reads and 30 writes per turn costs at most USD 0.00005 a turn beyond the free
quota, and the free quota alone covers more than 600 turns a day. Conversations
expire 30 days after their last turn; the TTL deletes of one conversation cost under
USD 0.00001. Storage stays far below the free GiB.

## Summary per query (2026-10-28 prices)

| Component | Typical corpus question | Web or summary question | Basis |
| --- | --- | --- | --- |
| Models | USD 0.026 mean (0.015 to 0.059) | USD 0.02 to 0.16, up to 0.42 | live traces, provider-priced tokens |
| Query embedding | under USD 0.00001 | under USD 0.00001 | token estimate |
| Tavily | usually none | free plan; USD 0.016 to 0.18 if paid | credit rules |
| Cloud Run | USD 0.0004 to 0.025, plus USD 2.28 a day while one instance is kept warm | USD 0.0008 to 0.025, plus the same | instance time at the us-west2 rate |
| Firestore | under USD 0.0001 | under USD 0.0001 | bound from the saver design |

Per query, the models dominate, and infrastructure is covered by free tiers at
this scale; the one standing cost is the warm instance kept for grading.

## Release-time action

Before publishing a dollar figure again, re-read each provider's pricing page and
update the date at the top of this file and `src/llm/pricing.py`.
