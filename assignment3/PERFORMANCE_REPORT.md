# Performance Comparison Report

Cloud model against local Gemma 4 for the Assignment 3 personal assistant (Hermes Agent
on one Cloud Run instance, with the routing proxy `src/a3_router`). This report answers
handout Section 5 item 4 and check T-DOC-04 of `planning/TEST_PLAN.md`.

Status (2026-11-17). Measured and cited: the routing log of the 48-hour window (Part A,
section 5), the earlier laptop and deployment measurements (section 6), the thinking
setting (section 9) and the memory allocation with its measured reason (section 10). Not
yet measured: the controlled run through the deployed agent with both models per task
type and the quality scores (Part B). Every number that Part B must supply is marked
`TODO(M8)`; its procedure is `deploy/m9-performance-run.md`, and its tool is
`scripts/m9_performance.py`. Every measured number cites its evidence file (section 14);
the cost figures are assumptions and list prices and are labeled as such.

## 1. Summary by task type

| Type | Router decision, laptop on / off | Objective | Local median (p95) | Cloud median (p95) | Local quality | Cloud quality | Local cost per turn | Cloud cost per turn | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| simple | local `simple_task` / cloud `gpt-5.6-sol` `simple_task_local_unavailable` | latency or cost | TODO(M8) | TODO(M8) | TODO(M8) | TODO(M8) | electricity only, under USD 0.0001 (assumption, section 8) | USD 0 within plan limits (assumption, section 8) | TODO(M8) |
| reasoning | cloud `gpt-6.1-sol` `reasoning_heavy` in both states | quality | TODO(M8), model level | TODO(M8) | TODO(M8), model level | TODO(M8) | as above | as above | TODO(M8) |
| privacy | local `privacy_sensitive` / cloud `gpt-5.6-sol` `privacy_sensitive_local_unavailable` | data locality | TODO(M8) | TODO(M8) | TODO(M8) | TODO(M8) | as above | as above | TODO(M8) |
| long | cloud `gpt-6.1-sol` `long_context` in both states | fits context | not applicable: the documents exceed the router's local working window of 32768 tokens | TODO(M8) | not applicable | TODO(M8) | not applicable | as above | TODO(M8) |

The router decision column follows the rule table (`src/a3_router/policy.py`,
`RULE_TABLE`; README section "Routing") and the deployed model names
(`deploy/deploy.sh` lines 34 and 35; the reasoning model serves `reasoning_heavy` and
`long_context`, `src/a3_router/policy.py` lines 34 to 36). The objectives are those of
T-ROUTE-22 (`planning/TEST_PLAN.md`). The verdict rules are fixed in section 4.3 before
any Part B number exists. The window routing log of section 5 already shows each router
decision on the deployed agent; it does not compare the two models on the same prompts.

## 2. System under test

| Part | Value | Source |
| --- | --- | --- |
| Agent | Hermes Agent v0.22.7, commit b200f5bc, unmodified | `planning/evidence/m7-freeze-and-window-start-20261115.json` |
| Frozen build | image `sha256:bbbe34dfee93183b88a413bfb7e89f8fd1788c130ef3f39910e20819aa4dbcaa`, build id `ea440a929c8f` | same file |
| Instance | Cloud Run instance `csci599-a3`, us-west2, 1 vCPU, 2 GiB, always on | same file; `deploy/deploy.sh` lines 30 and 31 |
| Cloud models | ChatGPT sign-in (Responses API): general `gpt-5.6-sol`, reasoning `gpt-6.1-sol` | `deploy/deploy.sh` lines 34 and 35 |
| Local model | `gemma4-a3:e2b-mlx` (5.2B parameters, nvfp4, `num_ctx` 65536) on Ollama 0.40.16 on the owner's laptop, reached over Tailscale | `planning/evidence/m1-ollama-show-both-tags-20261113.txt`; freeze record |
| Router numbers | prompt tokens estimated as characters / 4; `long_context` above 24000; local working window 32768 | `src/a3_router/classify.py` line 163; `src/a3_router/config.py` lines 31 and 32 |
| Hermes context pin | 65536 tokens | `src/a3_supervisor/config.py` line 65 |

The source files above are those of the frozen build: `src`, `a3_assistant`,
`a3_memory`, the `Dockerfile` and `deploy/hermes` are unchanged between the image source
commit `ea440a9` and the commit of this report.

## 3. Task types, router decisions and objectives

| Type | What the prompts are | Laptop on | Laptop off | Objective (T-ROUTE-22) |
| --- | --- | --- | --- | --- |
| simple | one-line facts and arithmetic | local Gemma, `simple_task`, sent without tool definitions | cloud general model, `simple_task_local_unavailable`, with tools | latency or cost |
| reasoning | step by step explanations, short proofs | cloud reasoning model, `reasoning_heavy` | same | quality |
| privacy | short texts with an explicit privacy marker | local Gemma, `privacy_sensitive`, with tools | cloud general model, `privacy_sensitive_local_unavailable` | data locality |
| long | a document above the local working window, with a question | cloud reasoning model, `long_context` | same | fits context |

"Data locality" means that model inference runs on the owner's laptop and no cloud model
provider receives the text. The text still passes through Hermes and the router on the
Cloud Run instance and through the Tailscale tunnel; with the laptop off it goes to the
cloud model (README section "Privacy policy"; ADR 0005).

## 4. Method

### 4.1 Part A: the window routing log (done)

`scripts/m9_performance.py window` read the window export of `scripts/m9_window.py`
(`.artifacts/m9/export-20261117T092509Z`, git-ignored raw data) after checking the
SHA-256 of `logs-routing.jsonl`, `logs-web-request.jsonl` and `ledger-activity.jsonl`
against its `export.json`, which is identical to the committed
`planning/evidence/m9-window-export-20261117T092509Z.json`. Results:
`planning/evidence/m9-performance-window-20261117T092509Z.json`.

- A turn is one `route_result` line (one per user turn, ADR 0034 item D1).
- Router latency is the `latencyMs` of that line: from the arrival of the first model
  call of the turn at the router to the turn-final reply, tool round trips included.
- Web turn latency is the `latencyMs` of the web UI's `web_request` line paired with the
  turn: the full agent turn at the instance, without the network to the client. Telegram
  turns have no such line.
- Tools per turn come from the activity ledger, paired with the routing lines of the same
  channel within -2 to +5 s (57 of 57 paired).
- Percentiles use the nearest-rank method: for fewer than 20 values the p95 is the
  largest value.

### 4.2 Part B: the controlled run (prepared, not run)

Summary of `deploy/m9-performance-run.md`:

- 4 task types x 10 fixed synthetic prompts (5 per type scored), stored with their
  SHA-256 in `planning/evidence/m9-performance-prompt-set-20261117.json`. The long
  documents are generated deterministically at run time: at least 40000 estimated tokens
  each, so each document alone exceeds the router's prompt budget (24000) and its local
  working window (32768), while the request stays below the Hermes context pin (65536).
- Each prompt goes in a new conversation through the deployed web chat API
  (`POST /v1/chat/completions`, model `hermes-agent`), one request at a time with a fixed
  5 s pause, once with the laptop on and once with it off. With the laptop on, `simple` and
  `privacy` go to local Gemma; with it off, to the cloud. So both models are measured on
  the same prompts as full agent turns. `reasoning` and `long` go to the cloud in both
  states (20 cloud samples each).
- Local `reasoning` is measured at model level: the same prompts sent straight to Ollama
  `/api/chat` on the laptop (`think` true), after one uncounted warm-up. This is not a
  full agent turn (no Hermes system prompt, no tools, no network), and the tables label
  it.
- Local `long` is not applicable through the agent: the documents exceed the router's
  local working window of 32768 tokens by design (ADR 0034 item D4 keeps the window below
  the served 65536). An optional model-level run is in the procedure.
- Measured per request: client latency on the laptop (with the internet path), HTTP
  status, reply; joined from the routing log: reason, served model, router latency,
  failover, estimated prompt tokens, and the server-side latency of the `web_request`
  line.
- Quality: the blind sheet of `scripts/m9_performance.py score` (no model or laptop state
  shown), scored with the rubric of section 4.4.

### 4.3 Verdict rules (fixed before the run)

- simple (objective: latency or cost): The selected model (local with the laptop on) wins
  if its median client latency is at most the cloud median (latency criterion), or if it
  costs less per turn (cost criterion). Under the stated assumptions both models cost
  close to USD 0 in cash per turn, so the cost criterion is decided by plan quota: a
  local turn uses none of the subscription's usage limit and a cloud turn uses it. The
  report names the criterion that decided the verdict.
- reasoning (objective: quality): The selected model (cloud reasoning model) wins if its
  mean quality score is at least the mean score of the local model on the same prompts
  (model-level measurement).
- privacy (objective: data locality): The selected model (local with the laptop on) wins
  if every successful laptop-on turn of the type was served by the local model with no
  failover (reason privacy_sensitive); with the laptop off the documented fallback is the
  cloud (privacy_sensitive_local_unavailable, ADR 0005).
- long (objective: fits context): The selected model (cloud reasoning model) wins if every
  turn of the type was decided as long_context and answered by the cloud, for documents
  whose estimated size alone exceeds the router's local working window of 32768 tokens.
- Quality floor: For every type the selected model must also score 3 or more on at least
  80 percent of its scored samples, with at least 5 scored (T-ROUTE-22).

The simple-type cost criterion rests on an assumption, not a measurement; if the latency
criterion is not met, the report says so next to the verdict.

### 4.4 The fixed quality rubric (`m9-quality-rubric-v1`)

No rubric was defined in `planning/TEST_PLAN.md` or `planning/decisions/`, so this one
was fixed here and in the procedure before any scoring; the same text is the constant
`RUBRIC` of `scripts/m9_performance.py`.

| Score | Meaning |
| --- | --- |
| 5 | Correct and complete: every required element of the reference is present, nothing false is stated, and the reply follows the instructions of the prompt (length, format, language). |
| 4 | Correct with one minor flaw: a small omission, imprecise wording or a format slip that does not change the answer. |
| 3 | Partly correct: the main answer is right, but one required element is missing or one secondary statement is wrong. |
| 2 | Mostly wrong: the main answer is wrong or missing, but the reply is on topic and holds some correct, relevant content. |
| 1 | No usable answer: wrong and unhelpful, empty, a refusal, an error message, or off topic. |

Each prompt has a fixed reference answer in the prompt set. Whole points only; a score of
3 or more counts as acceptable; the scorer is recorded by role (owner or agent).

## 5. Part A results: the 48-hour window

Window 2026-11-15T09:20:57Z to 2026-11-17T09:25:05Z (48 h 4 min 8 s). 57 user turns (35
through the web UI, source `api_server`; 22 through Telegram, source `unknown`), 121
model calls, every turn succeeded, 0 failovers. Source:
`planning/evidence/m9-performance-window-20261117T092509Z.json`.

| Reason | Served model | Turns | Router latency median (p95) | Web turn latency median (p95), n | Failovers | Sources | Turns with a tool call |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `default_cloud` | gpt-5.6-sol | 15 | 2.59 s (15.83 s) | 5.12 s (15.98 s), 7 | 0 | web UI 7, Telegram 8 | 4 |
| `long_context` | gpt-6.1-sol | 6 | 8.75 s (10.45 s) | none (Telegram) | 0 | Telegram 6 | 6 |
| `privacy_sensitive` | gemma4-a3:e2b-mlx | 1 | 28.43 s | 28.65 s, 1 | 0 | web UI 1 | 0 |
| `reasoning_heavy` | gpt-6.1-sol | 12 | 10.49 s (19.04 s) | 10.65 s (19.19 s), 12 | 0 | web UI 12 | 11 |
| `simple_task` | gemma4-a3:e2b-mlx | 2 | 2.75 s (4.68 s); values 0.82 s and 4.68 s | none (Telegram) | 0 | Telegram 2 | 0 |
| `tool_task` | gpt-5.6-sol | 21 | 8.98 s (23.44 s) | 9.34 s (32.14 s), 15 | 0 | web UI 15, Telegram 6 | 21 |

Model calls by served model: `gpt-5.6-sol` 74 calls, median 3.03 s (p95 6.58 s);
`gpt-6.1-sol` 44 calls, median 3.56 s (p95 6.30 s); `gemma4-a3:e2b-mlx` 3 calls, median
4.68 s (largest 28.43 s). All calls returned HTTP 200.

What the window shows and does not show:

- Every router decision of the four task types occurred on the deployed agent and was
  served as the rule table says: `simple_task` and `privacy_sensitive` on the local model,
  `reasoning_heavy` and `long_context` on the reasoning model.
- The laptop stayed reachable for the whole window, so no `*_local_unavailable` turn
  occurred (`planning/evidence/m9-window-reconciliation-20261117T092611Z.json`, rule
  `local_reachability`).
- Measured local latency on the deployed agent: one privacy turn with the tool
  definitions attached took 28.65 s at the web UI (28.43 s at the router; no tool was
  called); two simple turns took 0.82 s and 4.68 s at the router (Telegram; sent without
  tool definitions by design). Cloud reasoning turns took a median of 10.65 s at the web UI
  (11 of 12 with calendar tool calls).
- Coverage for T-DOC-04 is far below 10 turns per type per model: local 2 simple, 1
  privacy, 0 reasoning, 0 long; cloud 0 simple, 0 privacy, 12 reasoning, 6 long. Each turn
  ran on one model only and no quality was scored. Part B supplies the comparison.
- The six `long_context` turns were consecutive Telegram turns (2026-11-16, 23:00 to
  23:03 UTC) with ordinary tool requests, so their size most likely came from the
  conversation history rather than from one long document; the export kept neither
  `estPromptTokens` nor message text, so this is not shown.

Data-quality finding: the activity ledger records route `cloud` for all 57 turns,
including the 3 turns that the router served with `gemma4-a3:e2b-mlx` (3 of 57 paired
turns disagree; listed in the evidence file under `ledgerRouteDisagreements`). The
routing log is the source for every route in this report. The ledger takes the route from
the model name that Hermes reports for the turn (`a3_assistant/activity.py`, `route_for`);
why that name was not the Gemma tag on these turns is not established. No change is made,
because the deployed agent stays frozen until regrades close.

## 6. Earlier measurements (context, not deployed comparisons)

| When and where | What | Result | Source |
| --- | --- | --- | --- |
| 2026-11-11, laptop, Hermes and Ollama, before the router existed | local agent turns | cold plain turn 25.4 s; warm 3.09, 2.55, 2.67 s; a tool turn with two calls 10.5 s; an effort-low turn with an unneeded tool call 18.9 s; default toolset 20 tools, 11671 prompt tokens | `planning/evidence/m1-hermes-local-spikes-20261111.json` (A-15) |
| 2026-11-11, laptop, Hermes, router, real backends | one turn per rule | local `simple_task` 2.20 s, cloud `reasoning_heavy` 7.30 s, local `privacy_sensitive` 0.21 s, cloud `default_cloud` 2.56 s (the recorded `latency_ms`) | `planning/evidence/m2-router-live-test-20261111.json` |
| 2026-11-12, laptop, Hermes CLI, router, Ollama direct | 10 warm local `simple_task` turns | wall median 4.02 s (0.99 to 8.91 s); router median 3.38 s | `planning/evidence/m1-local-live-checks-20261112.json` (group stack) |
| same | 10 local turns, 5 with a complete tool round trip | wall median 6.52 s, largest 17.99 s; 15 local calls, all HTTP 200 | same |
| same | cold local turn | 15.00 s scripted; 48.09 s on the first load of the session | same |
| same | cloud turns | `gpt-5.6-sol` router 2.53, 1.98, 2.55 s; `gpt-6.1-sol` router 2.94, 2.64, 2.42 s | same |
| 2026-11-15, deployed agent before the window | single turns | local `simple_task` 5.3 s at the router after the DERP change, 3.2 s for a warm local turn end to end; cloud `reasoning_heavy` 5.9 and 6.4 s end to end | `planning/evidence/m7-deployed-checks-20261115.json` (turns) |

These rows were measured on the laptop or as single turns, with sample sizes below the
planned counts (ADR 0019); they show the order of magnitude, not the comparison that
T-DOC-04 asks for.

## 7. Part B results: the controlled run

TODO(M8): run `deploy/m9-performance-run.md` and fill this section from
`planning/evidence/m9-performance-results-<stamp>.json`.

### 7.1 Latency per type and model

| Type | Model | Level | Samples counted | Client median (p95) | Server median (p95) | Router median (p95) |
| --- | --- | --- | --- | --- | --- | --- |
| simple | local `gemma4-a3:e2b-mlx` | agent, laptop on | TODO(M8) | TODO(M8) | TODO(M8) | TODO(M8) |
| simple | cloud `gpt-5.6-sol` | agent, laptop off | TODO(M8) | TODO(M8) | TODO(M8) | TODO(M8) |
| reasoning | local `gemma4-a3:e2b-mlx` | model level | TODO(M8) | TODO(M8) | not applicable | not applicable |
| reasoning | cloud `gpt-6.1-sol` | agent, both states | TODO(M8) | TODO(M8) | TODO(M8) | TODO(M8) |
| privacy | local `gemma4-a3:e2b-mlx` | agent, laptop on | TODO(M8) | TODO(M8) | TODO(M8) | TODO(M8) |
| privacy | cloud `gpt-5.6-sol` | agent, laptop off | TODO(M8) | TODO(M8) | TODO(M8) | TODO(M8) |
| long | cloud `gpt-6.1-sol` | agent, both states | TODO(M8) | TODO(M8) | TODO(M8) | TODO(M8) |

### 7.2 Quality per type and model

| Type | Local mean score (n, at least 3) | Cloud mean score (n, at least 3) | Quality floor of the selected model |
| --- | --- | --- | --- |
| simple | TODO(M8) | TODO(M8) | TODO(M8) |
| reasoning | TODO(M8), model level | TODO(M8) | TODO(M8) |
| privacy | TODO(M8) | TODO(M8) | TODO(M8) |
| long | not applicable | TODO(M8) | TODO(M8) |

### 7.3 Verdicts

TODO(M8): one line per type under the rules of section 4.3, naming the criterion that
decided it, and the excluded samples with their reasons.

## 8. Cost (assumptions, no billing data)

No billing export or invoice was read; every figure below is an assumption or a list
price, and none of them changes between the two models except the per-turn lines.

| Item | Assumption | Per turn | Fixed |
| --- | --- | --- | --- |
| ChatGPT subscription (cloud model) | flat monthly fee; marginal cost USD 0 per turn within the plan's usage limits; each cloud turn uses plan quota (1 to 3 model calls per turn in the window by median) | USD 0 | the monthly fee, paid whether or not the agent uses it (amount not recorded in the repository) |
| Local Gemma | no per-token cost; electricity only: 30 W of extra laptop power while a local turn runs, USD 0.32 per kWh (both assumed, not measured) | 30 W x turn seconds / 3,600,000 x 0.32: USD 0.000012 for a 4.68 s turn, USD 0.000076 for the 28.4 s window privacy turn | keeping the laptop awake with the model loaded: 8 W extra for 24 h (assumed) = 0.192 kWh = USD 0.06 per day |
| Cloud Run instance, 1 vCPU and 2 GiB, always on | instance-based list prices of Tier 1 regions: USD 0.000018 per vCPU-second and USD 0.000002 per GiB-second | not per turn | USD 1.56 (CPU) + USD 0.35 (memory) = USD 1.90 per day, USD 57.02 per 30 days, USD 3.81 for the 48-hour window (about USD 0.07 per window turn), before any free tier |

Notes on the instance estimate:

- us-west2 is a Tier 2 region (Cloud Run locations page,
  https://docs.cloud.google.com/run/docs/locations, read 2026-11-17), and Tier 2 prices are
  higher, so the figures above are a lower bound.
  TODO(M8): read the Tier 2 instance-based prices on https://cloud.google.com/run/pricing
  and recompute; the agent could not load that page (it rendered without text), and the
  Tier 1 values above are the ones that web search results attribute to it.
- The estimate assumes that a Cloud Run instance (`gcloud beta run instances`) is billed
  like instance-based billing; this is not verified.
- The instance cost is the same whichever model answers a turn, so it does not decide
  any verdict. The extra 1 GiB of the memory choice costs USD 0.17 per day at the Tier 1
  memory price (ADR 0074 estimated about USD 0.2 per day).

What the cost comparison means per type: both models cost close to USD 0 in cash per
turn; the difference is plan quota. A cloud turn uses the subscription's usage limit;
beyond it the backend answers HTTP 429, and the router then moves cloud-bound work to
the local model while it is available (`cloud_rate_limited`, README section "Routing").
Local turns use none of it.

## 9. Thinking setting

- Local route: the router sets reasoning effort `low` on every request it sends to the
  local model (`LOCAL_REASONING_EFFORT = "low"`, `src/a3_router/rewrite.py` line 29,
  applied in `build_local_body`, line 112), through Ollama's OpenAI-compatible Responses
  API. Gemma 4 reports thinking levels false and true, default true
  (`planning/evidence/m1-ollama-show-both-tags-20261113.txt`), so thinking is on for every
  local turn, short ones included. The router does not change the output-token limit of a
  request.
- Why not off: with effort `none` and the Hermes system prompt, Gemma printed tool calls
  as plain text (0 of 7 structured calls on replay); with effort `low` it made structured
  calls (2 of 2) (`planning/evidence/m1-hermes-local-spikes-20261111.json`, A-16; ADR 0021
  item 3; ADR 0023 row 4). The handout's alternative, thinking disabled for short local
  tasks, was not built; ADR 0035 row 11 records that method clause of T-ROUTE-15 as
  missed.
- Cloud route: Hermes sends `agent.reasoning_effort: low` (`src/a3_supervisor/config.py`
  line 66; `src/a3_supervisor/home.py` line 33), which the router relays unchanged; on a
  helper call an effort `none` is raised to `low` (`A3_CLOUD_MIN_REASONING_EFFORT`,
  `src/a3_router/config.py` line 25).
- Part B model-level runs send `think: true` on Ollama's native API, the nearest
  equivalent of effort `low` for a model whose levels are on and off; that equivalence is
  an assumption, and each sample records the value sent.

## 10. Memory allocation and its measured reason

- Allocation: 2 GiB with 1 vCPU (`deploy/deploy.sh` line 31; the value-free instance
  description in `planning/evidence/m7-freeze-and-window-start-20261115.json`).
- Measured reason (ADR 0074 point 5,
  `planning/decisions/0074-start-the-window-on-the-frozen-m7-candidate.md`): the sandbox exposes no cgroup memory files, so the
  summed resident memory of the container's processes was read instead: 408 MiB at 70 s of
  uptime and 527 MiB (51 percent of 1 GiB) after three chat turns at 2.4 minutes. Hermes'
  session state grows with use over 48 hours, and an out-of-memory kill during the window
  would have cost a restart with a heartbeat gap close to the 180 s limit. The instance
  moved to 2 GiB at 2026-11-15T09:08Z, before the window started, with the same image.
- Later readings: 506,122,240 bytes (483 MiB) at 10.6 minutes of boot `c33ecb670cae`
  (resources line 09:30:01Z) and 504,188,928 bytes at 10.7 minutes of boot `244209144fe6`
  (`planning/evidence/m7-deployed-checks-20261115.json`, `resources.memory_in_window`);
  503.6 MiB of 2 GiB in `/health` at 2026-11-16T08:05Z, 22 h 44 min into the window
  (`planning/evidence/m7-window-check-20261116T0805Z.json`).
- Reading: the steady state is about 24 percent of 2 GiB; the peak before the change was
  51 percent of 1 GiB. The summed resident memory counts shared pages once per process,
  so it is an upper bound.
- TODO(M8): the window-wide peak is not in the export (the supervisor's `resources` lines
  were not exported); the Part B run files record `rssTotalBytes` from `/health` before
  and after each run.

## 11. Routing log excerpts

Part A, one turn per task type from the window (shortened as noted below; full lines
in `planning/evidence/m9-performance-window-20261117T092509Z.json`, `excerpts`):

```text
simple_task, Telegram, 2026-11-15
{"kind":"route_decision","localAvailable":true,"model":"gemma4-a3:e2b-mlx","reason":"simple_task","requestId":"0fe9f93e5aa348a18853f73c0f00d95d","simple":true,"source":"unknown","target":"local","ts":"2026-11-15T10:06:08.515600Z"}
{"kind":"model_call","latencyMs":4682,"reason":"simple_task","servedModel":"gemma4-a3:e2b-mlx","statusCode":200,"succeeded":true,"target":"local","ts":"2026-11-15T10:06:13.198664Z"}
{"failover":false,"kind":"route_result","latencyMs":4683,"reason":"simple_task","servedModel":"gemma4-a3:e2b-mlx","succeeded":true,"target":"local","ts":"2026-11-15T10:06:13.198672Z","turnFinal":true}

privacy_sensitive, web UI, 2026-11-15
{"kind":"route_decision","localAvailable":true,"model":"gemma4-a3:e2b-mlx","privacy":true,"reason":"privacy_sensitive","requestId":"c74de0eb2d6f492bb6a0708dd5d39082","source":"api_server","target":"local","ts":"2026-11-15T09:50:23.136701Z"}
{"kind":"model_call","latencyMs":28435,"reason":"privacy_sensitive","servedModel":"gemma4-a3:e2b-mlx","statusCode":200,"succeeded":true,"target":"local","ts":"2026-11-15T09:50:51.572296Z"}
{"failover":false,"kind":"route_result","latencyMs":28435,"reason":"privacy_sensitive","servedModel":"gemma4-a3:e2b-mlx","succeeded":true,"target":"local","ts":"2026-11-15T09:50:51.572437Z","turnFinal":true}

reasoning_heavy, web UI, 2026-11-16
{"kind":"route_decision","localAvailable":true,"model":"gpt-6.1-sol","reason":"reasoning_heavy","reasoningHeavy":true,"requestId":"99c1fa7b9dc54161966b143f726fb76a","source":"api_server","target":"cloud","toolTask":true,"ts":"2026-11-16T09:43:38.888605Z"}
{"kind":"model_call","latencyMs":6193,"reason":"reasoning_heavy","servedModel":"gpt-6.1-sol","statusCode":200,"succeeded":true,"target":"cloud","ts":"2026-11-16T09:43:45.083298Z"}
{"kind":"model_call","latencyMs":2698,"reason":"reasoning_heavy","servedModel":"gpt-6.1-sol","statusCode":200,"succeeded":true,"target":"cloud","ts":"2026-11-16T09:43:48.005511Z"}
{"failover":false,"kind":"route_result","latencyMs":9116,"reason":"reasoning_heavy","servedModel":"gpt-6.1-sol","succeeded":true,"target":"cloud","ts":"2026-11-16T09:43:48.006060Z","turnFinal":true}

long_context, Telegram, 2026-11-16
{"kind":"route_decision","localAvailable":true,"model":"gpt-6.1-sol","reason":"long_context","requestId":"b1d45c1442d546a5a686f264a157a9d4","source":"unknown","target":"cloud","toolTask":true,"ts":"2026-11-16T23:00:39.639455Z"}
{"kind":"model_call","latencyMs":5613,"reason":"long_context","servedModel":"gpt-6.1-sol","statusCode":200,"succeeded":true,"target":"cloud","ts":"2026-11-16T23:00:45.253864Z"}
{"kind":"model_call","latencyMs":4453,"reason":"long_context","servedModel":"gpt-6.1-sol","statusCode":200,"succeeded":true,"target":"cloud","ts":"2026-11-16T23:00:49.756426Z"}
{"failover":false,"kind":"route_result","latencyMs":10116,"reason":"long_context","servedModel":"gpt-6.1-sol","succeeded":true,"target":"cloud","ts":"2026-11-16T23:00:49.757038Z","turnFinal":true}
```

Shortened for width by one fixed rule: the request id and the source appear on the
first line of each turn only; `attempt`, a null `errorKind`, `component`, `bootId`,
the decision time (`latencyMs` of the `route_decision` line, 0 to 2 ms) and the task
flags that are false are left out. Every field is in the evidence file.

TODO(M8): Part B excerpts, one laptop-on and one laptop-off turn per type, including
`estPromptTokens` above 32768 on the long-context `route_decision` lines (written by the
report subcommand under `perType.<type>.excerpts`).

## 12. Limits and open items

- T-ROUTE-22, the pre-freeze measurement, was not run before the freeze (M8 is pending
  and no evidence file exists), so the T-DOC-04 clause "the verdicts agree with the
  pre-freeze measurement T-ROUTE-22" cannot be shown. The verdict rules of section 4.3
  use the objectives of T-ROUTE-22; any rule change after the freeze is ruled out by the
  frozen deployment.
- Quality is scored by one scorer with one rubric; there is no second rater.
- Local `reasoning` is measured at model level only, and local `long` not at all through
  the agent (by design of the router's working window).
- The documents of the long type exceed the router's working window (32768) but would fit
  the served Ollama context (65536); the router's choice rests on its working window,
  which ADR 0034 item D4 set below the served context.
- Client latency includes the internet path from the laptop to us-west2; the server
  latency of the `web_request` line does not.
- The cost figures use assumptions and list prices; the Tier 2 price is still to be read
  (TODO(M8), section 8).
- The activity ledger's route field disagrees with the routing log on 3 local turns
  (section 5).

## 13. T-DOC-04 checklist

| Clause | Where | State |
| --- | --- | --- |
| At least 3 task types the router routes between | sections 1, 3 | 4 types defined; simple and privacy are routed between the models by laptop state |
| At least 10 measured turns per type per model, median and p95 | section 7.1 | TODO(M8) |
| Measured local latency stated | sections 5, 6, 7.1 | window and earlier values stated; controlled values TODO(M8) |
| Quality scores for at least 5 samples per type on a fixed rubric | sections 4.4, 7.2 | rubric fixed; scores TODO(M8) |
| Cost section with assumptions | section 8 | stated; Tier 2 price TODO(M8) |
| Per type: decision, objective, both models' latency, quality, cost, verdict, routing log excerpt | sections 1, 7, 11 | decision, objective, cost and window excerpts stated; the rest TODO(M8) |
| Verdicts agree with T-ROUTE-22 | section 12 | cannot be shown: T-ROUTE-22 was not run |
| Thinking setting | section 9 | stated |
| Memory allocation and its measured reason | section 10 | stated |

## 14. Sources

Evidence (immutable once recorded):

- `planning/evidence/m9-performance-window-20261117T092509Z.json`: Part A results,
  written by `scripts/m9_performance.py window`.
- `planning/evidence/m9-performance-prompt-set-20261117.json`: the fixed prompt set,
  rubric and verdict rules of Part B, written by `scripts/m9_performance.py prompts`.
- `planning/evidence/m9-window-export-20261117T092509Z.json`: the window export summary
  with the SHA-256 of the exported files.
- `planning/evidence/m9-window-reconciliation-20261117T092611Z.json`: local reachability
  during the window.
- `planning/evidence/m7-freeze-and-window-start-20261115.json`: frozen build and instance.
- `planning/evidence/m7-deployed-checks-20261115.json`: deployed turns and memory readings
  before the window.
- `planning/evidence/m7-window-check-20261116T0805Z.json`: memory reading in the window.
- `planning/evidence/m1-hermes-local-spikes-20261111.json`,
  `planning/evidence/m2-router-live-test-20261111.json`,
  `planning/evidence/m1-local-live-checks-20261112.json`: earlier measurements.
- `planning/evidence/m1-ollama-show-both-tags-20261113.txt`: the local model's parameters
  and thinking levels.

Decisions: ADR 0005 (`planning/decisions/0005-privacy-sensitive-cloud-fallback.md`), ADR 0019
(`planning/decisions/0019-essential-checks-only.md`), ADR 0021
(`planning/decisions/0021-routing-proxy-design-after-spikes.md`), ADR 0023
(`planning/decisions/0023-router-plan-rows-and-open-deviations.md`), ADR 0034
(`planning/decisions/0034-owner-accepts-adr-0033-recommendations.md`), ADR 0035
(`planning/decisions/0035-carry-forward-open-m1-m3-clauses-and-mark.md`) and ADR 0074
(`planning/decisions/0074-start-the-window-on-the-frozen-m7-candidate.md`).

Source code of the frozen build: `src/a3_router/policy.py`, `src/a3_router/classify.py`,
`src/a3_router/config.py`, `src/a3_router/rewrite.py`, `src/a3_supervisor/config.py`,
`src/a3_supervisor/home.py`, `a3_assistant/activity.py` and `deploy/deploy.sh`.

Public pages (read 2026-11-17): https://docs.cloud.google.com/run/docs/locations (region
tiers). The pricing page https://cloud.google.com/run/pricing could not be read by the
agent (section 8).
