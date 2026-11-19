# Performance Comparison Report

Cloud model against local Gemma 4 for the Assignment 3 personal assistant (Hermes Agent
on one Cloud Run instance, with the routing proxy `src/a3_router`). This report answers
handout Section 5 item 4 and check T-DOC-04 of `planning/TEST_PLAN.md`.

Status (2026-11-17, after the controlled run). Part A, the routing log of the 48-hour
window, is in section 5. Part B, the controlled run through the deployed agent, took
place on 2026-11-17 from 21:44Z to 23:00Z, after the window and after the freeze (build id
`ea440a929c8f` and the frozen image digest in every agent run header); its results file is
`planning/evidence/m9-performance-results-20261117T230231Z.json`, and an agent scored
quality on the blind sheet. Under the fixed rules of section 4.3, reasoning (cloud) and
privacy (local) pass; simple and long fail on the quality floor. Read on the routing
decision alone, the question the rubric asks, the router's choice met its type's
objective for reasoning, privacy and long, and for simple on latency (section 7.5). Two
findings of the run change what the deployed agent does with simple and long requests
(section 7.4). Every
measured number cites its evidence file (section 14); the cost figures are assumptions
and list prices and are labeled as such.

## 1. Summary by task type

| Type | Router decision, laptop on / off | Objective | Local median (p95) | Cloud median (p95) | Local quality | Cloud quality | Local cost per turn | Cloud cost per turn | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| simple | local `simple_task` / cloud `gpt-5.6-sol` `simple_task_local_unavailable`, from the second message of a conversation; a first message went to the cloud as `tool_task` (10 of 10 with the laptop on, 10 of 10 with it off) | latency or cost | 1.12 s (6.09 s), n=10 | 3.61 s (14.13 s), n=10, second messages; 3.14 s (7.15 s), n=30, all cloud simple turns | 3.4 (n=5; 3 of 5 at 3 or more) | 5.0 (n=15) | USD 0.000003 | USD 0 | latency criterion met; quality floor not met, so the selected model does not win |
| reasoning | cloud `gpt-6.1-sol` `reasoning_heavy` in both states | quality | 20.63 s (53.98 s), n=10, model level | 4.57 s (12.76 s), n=20 | 4.6 (n=5), model level | 5.0 (n=10) | USD 0.000055, model level | USD 0 | the selected model (cloud) wins on quality; floor met |
| privacy | local `privacy_sensitive` / cloud `gpt-5.6-sol` `privacy_sensitive_local_unavailable` | data locality | 10.95 s (16.76 s), n=10 | 4.03 s (5.05 s), n=10 | 3.6 (n=5; 4 of 5 at 3 or more) | 4.8 (n=5) | USD 0.000029 | USD 0 | the selected model (local) wins on data locality: 10 of 10 laptop-on turns served locally; floor met |
| long | cloud `gpt-6.1-sol` `long_context` in both states | fits context | not applicable: above the router's prompt budget | 3.98 s (6.57 s), n=20 | not applicable | 1.8 (n=10; 4 of 10 at 3 or more) | not applicable | USD 0 | fits context: 20 of 20 on the cloud; quality floor not met (the input was cut and the question lost), so the selected model does not win |

Latency is the client latency measured on the laptop: median and nearest-rank p95 (for
fewer than 20 samples the p95 is the largest value). Quality is the mean score of the
scored samples on the rubric of section 4.4. The cost per turn applies the assumptions of
section 8 to the local median. All numbers come from
`planning/evidence/m9-performance-results-20261117T230231Z.json`: the groups under
`perType`, and its `samples` rows for the figures per run (the 3.61 s simple cloud
median is the warm-up run `20261117T225758Z-off` alone).

The router decision column follows the rule table (`src/a3_router/policy.py`,
`RULE_TABLE`; README section "Routing") and the deployed model names
(`deploy/deploy.sh` lines 34 and 35; the reasoning model serves `reasoning_heavy` and
`long_context`, `src/a3_router/policy.py` lines 34 to 36). The objectives are those of
T-ROUTE-22 (`planning/TEST_PLAN.md`). The verdict rules were fixed in section 4.3 and in
the prompt-set record before the run.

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
| long | a document of about 40,000 estimated tokens with a question at its end | cloud reasoning model, `long_context` | same | fits context |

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

### 4.2 Part B: the controlled run (done)

`deploy/m9-performance-run.md` holds the procedure; in short:

- 4 task types x 10 fixed synthetic prompts (5 per type scored), stored with their SHA-256
  in `planning/evidence/m9-performance-prompt-set-20261117.json` before the run. The long
  documents were generated deterministically at run time: 40,100 to 40,128 estimated
  tokens each as sent, above the router's prompt budget (24000) and its local working
  window (32768) and below the Hermes context pin (65536). Hermes cut each one before it
  reached the router (finding 2, section 7.4).
- Each prompt went in a new conversation through the deployed web chat API
  (`POST /v1/chat/completions`, model `hermes-agent`), one request at a time with a fixed
  5 s pause, once with the laptop on and once with the local model unreachable (`/health`
  reporting `local_model` `down`, which the tool checks before each run).
- A conversation's first message is routed differently (finding 1), so the 10 simple
  prompts were also run as the second message of their conversation, after a neutral
  first turn `Hi` (`--warmup-first`), with the laptop on and with it off. The simple
  comparison uses these two runs; the first-message runs are reported as well.
- Local `reasoning` was measured at model level: the same prompts sent straight to Ollama
  `/api/chat` on the laptop (`think` true), after one uncounted warm-up. This is not a
  full agent turn (no Hermes system prompt, no tools, no network).
- Local `long` is not measured: the router sends a prompt above its 24000-token prompt
  budget to the cloud by design (ADR 0034 item D4 keeps the local model inside its
  working window).
- Measured per request: client latency on the laptop (with the internet path), HTTP
  status and reply; joined from the routing log: reason, served model, router latency,
  failover, estimated prompt tokens, and the server latency of the web UI's `web_request`
  line. All 110 samples got HTTP 200; each of the 100 agent samples matched exactly one
  router turn and one `web_request` line; no turn failed over; none was excluded. Every
  agent turn was a single model call: no tool was called, although the tool definitions
  were attached on every route except a local `simple_task` turn (scored run files).
- Quality: the blind sheet of `scripts/m9_performance.py score`, 55 scored samples, scored
  by an agent (the sheet records the scorer as `agent`) with the rubric of section 4.4.

Runs (raw files git-ignored under `.artifacts/m9/perf/`; the results file lists the
scored file of each with its SHA-256):

| Run | Laptop | Prompts | Conversation | Tool version (`toolSha256` of the run header) |
| --- | --- | --- | --- | --- |
| `20261117T214404Z-on` | on | all 40 | each prompt the first message | `f2ea27d5827a`, the version of the prompt-set record |
| `20261117T215136Z-ollama-reasoning` | not applicable | 10 reasoning | direct Ollama, model level | `f2ea27d5827a` |
| `20261117T220439Z-on` | on | 10 simple | second message, after `Hi` | `aca7a6b82f5b`, with `--warmup-first` |
| `20261117T225149Z-off` | off | all 40 | each prompt the first message | `aca7a6b82f5b` |
| `20261117T225758Z-off` | off | 10 simple | second message, after `Hi` | `aca7a6b82f5b` |

Not used: two smoke runs (`smoke/20261117T214221Z-on`, 2 requests;
`smoke/20261117T220412Z-on`, 1 request) and `20261117T220134Z-on`, a first warm-up attempt
made with an earlier version of the warm-up code (`aa612c66e9d5`), in which all 10 simple
prompts still went to the cloud as `tool_task`. The tool was then changed so that the
warm-up turn carries the prompt's own conversation tag and both requests form one
conversation (`agent_warmup` in `scripts/m9_performance.py`).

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

Source of every number: `planning/evidence/m9-performance-results-20261117T230231Z.json`
(the groups under `perType`; the figures per run from its `samples` rows).

### 7.1 Latency per type and model

| Type | Model | Runs | Reason | Counted | Client median (p95) | Server median (p95) | Router median (p95) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| simple | local `gemma4-a3:e2b-mlx` | `20261117T220439Z-on`, second messages | `simple_task` | 10 | 1.12 s (6.09 s) | 0.96 s (5.94 s) | 0.84 s (5.83 s) |
| simple | cloud `gpt-5.6-sol` | `20261117T225758Z-off`, second messages | `simple_task_local_unavailable` | 10 | 3.61 s (14.13 s) | 3.50 s (14.01 s) | 3.40 s (13.92 s) |
| simple | cloud `gpt-5.6-sol` | `20261117T214404Z-on`, first messages | `tool_task` | 10 | 2.51 s (4.29 s) | 2.41 s (4.03 s) | 2.28 s (3.89 s) |
| simple | cloud `gpt-5.6-sol` | `20261117T225149Z-off`, first messages | `tool_task` | 10 | 3.32 s (7.15 s) | 3.20 s (6.91 s) | 3.04 s (6.77 s) |
| simple | cloud `gpt-5.6-sol` | the three cloud runs above together | both | 30 | 3.14 s (7.15 s) | 3.02 s (6.91 s) | 2.87 s (6.77 s) |
| reasoning | local `gemma4-a3:e2b-mlx` | `20261117T215136Z-ollama-reasoning`, model level | not routed | 10 | 20.63 s (53.98 s) | not applicable | not applicable |
| reasoning | cloud `gpt-6.1-sol` | `20261117T214404Z-on` and `20261117T225149Z-off` | `reasoning_heavy` | 20 | 4.57 s (12.76 s) | 4.42 s (12.65 s) | 4.28 s (12.52 s) |
| privacy | local `gemma4-a3:e2b-mlx` | `20261117T214404Z-on` | `privacy_sensitive` | 10 | 10.95 s (16.76 s) | 10.83 s (16.62 s) | 10.66 s (16.45 s) |
| privacy | cloud `gpt-5.6-sol` | `20261117T225149Z-off` | `privacy_sensitive_local_unavailable` | 10 | 4.03 s (5.05 s) | 3.89 s (4.91 s) | 3.74 s (4.78 s) |
| long | cloud `gpt-6.1-sol` | `20261117T214404Z-on` and `20261117T225149Z-off` | `long_context` | 20 | 3.98 s (6.57 s) | 3.72 s (6.37 s) | 3.34 s (6.14 s) |

Client latency is measured on the laptop and includes the internet path to us-west2;
server latency is the web UI's `web_request` line (the full agent turn at the instance);
router latency runs from the first model call of the turn to its final reply. The
measured local latency of a full agent turn with tools is the privacy row (10.95 s median,
tool definitions attached); a local `simple_task` turn is sent without tool definitions by
design (1.12 s median). The simple cloud figure of the report tool's group (3.14 s) mixes
second messages with first messages, which the router classified as `tool_task`; the
like-for-like cloud figure is the second-message run (3.61 s).

### 7.2 Quality per type and model

| Type | Local mean (scored; at 3 or more) | Cloud mean (scored; at 3 or more) | Floor of the selected model | What the low scores were |
| --- | --- | --- | --- | --- |
| simple | 3.4 (5; 3) | 5.0 (15; 15) | local: not met (3 of 5) | S01 answered 511 (17 x 23 = 391); S02 printed a tool call as text (`tool_code: search(...)`) instead of an answer. The unscored S09 printed a tool call as text too. |
| reasoning | 4.6 (5; 5), model level | 5.0 (10; 10) | cloud: met | two local answers scored 4 |
| privacy | 3.6 (5; 4) | 4.8 (5; 5) | local: met (4 of 5) | P01 kept the noise but dropped the dog and the lost sleep (2); P04 gave strategies rather than ways of asking (3); P05 was not very friendly and did not ask guests to keep the surprise (3) |
| long | not applicable | 1.8 (10; 4) | cloud: not met | every reply said the log was cut off and the question was missing; 6 scored replies asked for the question (1), 4 also gave the inventory tag from the part that arrived (3) |

Scores and notes are those of the scored run files (sheet scorer `agent`); the means come
from the results file.

### 7.3 Verdicts

Under the rules of section 4.3 (results file, `perType.<type>.verdict`):

- simple: latency criterion met (local 1.12 s against 3.61 s for the cloud on the same
  second messages, and against 3.14 s over all 30 cloud simple turns); the cost criterion
  holds by assumption (plan quota); the quality floor is not met (3 of 5 local answers at
  3 or more, 80 percent required). The selected model does not win. On the deployed agent
  a simple first message never reaches the local model (finding 1).
- reasoning: the selected model (cloud) wins on quality, 5.0 against 4.6 for the local
  model at model level, with the floor met; it is also faster, 4.57 s against 20.63 s.
- privacy: the selected model (local) wins on data locality: 10 of 10 laptop-on turns
  were served by `gemma4-a3:e2b-mlx` with no failover, and the floor is met (4 of 5). The
  local model is slower (10.95 s against 4.03 s) and scores lower (3.6 against 4.8).
- long: the fits-context objective holds: all 20 turns were decided `long_context` and
  answered by the cloud; under the router's rules only the cloud path takes a prompt
  above the 24000-token budget. The quality floor is not met (1.8; 4 of 10 at 3 or more)
  because Hermes cut the input and the question was lost (finding 2). The selected model
  does not win.

No sample was excluded from the statistics.

### 7.4 Findings

1. First-turn routing. Hermes adds per-turn notes (the skills index and plugin context)
   to the first user message of a conversation, and the router classifies that text. All
   10 simple prompts sent as first messages went to the cloud as `tool_task` (10 of 10
   with the laptop on, 10 of 10 with it off). The same prompts sent as the second message
   after a neutral first turn went 10 of 10 to local Gemma as `simple_task` with the
   laptop on, and 10 of 10 to the cloud as `simple_task_local_unavailable` with it off.
   The simple comparison therefore uses the second-message runs; the first-message
   behaviour is reported in 7.1. Privacy-marked and cloud-bound requests are not affected
   (10 of 10 privacy first messages were served locally). Evidence:
   `planning/evidence/m8-routing-first-turn-20261117.json` (branch
   `a3/m8-acceptance-runs`, finding 1) and the results file.
2. Long-input cut. Hermes keeps about the first 64,000 characters of one message. The long
   documents (40,100 to 40,128 estimated tokens as sent) reached the router at 27,423 to
   27,462 estimated tokens, above the 24000-token prompt budget and inside the 32768
   working window, and the question at the end was lost; every reply said the log was cut
   off (18 of 20 named Day 132). Long-context quality is therefore 1.8: the fits-context
   objective holds, but the quality floor fails. Evidence: the same M8 file (finding 2)
   and the results file (`estPromptTokens` and `promptEstTokens` of the long samples).
3. Local Gemma on simple prompts: 2 of 5 scored answers were unusable, a tool call printed
   as text and 511 instead of 391. Local is faster (median 1.12 s against 3.61 s on the
   same second messages, 3.14 s over all cloud simple turns) but misses the floor (3 of 5
   at 3 or more).
4. Privacy: local 3.6 against cloud 4.8; local wins on data locality (10 of 10 served on
   the laptop), at about 2.7 times the cloud latency (10.95 s against 4.03 s).
5. Reasoning: cloud 5.0 against local 4.6 at model level, and the cloud is much faster
   (4.57 s against 20.63 s; local p95 53.98 s).

### 7.5 Routing decisions against the rubric (a reading of section 7)

The rubric asks for evidence that the routing decisions were correct for at least three
task types. The verdicts of 7.3 answer a stricter question: they also require the answers
of the selected model to meet the quality floor of section 4.3, so they include effects
that happen before the router (the Hermes input cut) and the answer quality of the local
model. This reading judges the routing decision alone. It uses the same data, nothing is
re-measured or re-scored, and the verdicts of 7.3 stay as recorded; it was added on
2026-11-19, after the run.

| Type | Where the router sent it | Objective | Decision met its objective |
| --- | --- | --- | --- |
| reasoning | cloud `gpt-6.1-sol` as `reasoning_heavy`, in both laptop states (n=20) | quality | yes: cloud 5.0 against local 4.6, and 4.57 s against 20.63 s |
| privacy | local `gemma4-a3:e2b-mlx` as `privacy_sensitive` with the laptop on, 10 of 10 with no failover; the cloud, as the README policy states, with the laptop off | data locality | yes: every laptop-on turn was served on the laptop |
| long | cloud `gpt-6.1-sol` as `long_context`, 20 of 20 | fits context | yes: only the cloud path takes a prompt above the 24000-token budget; the low answer quality (1.8) comes from Hermes cutting the message before the router saw it (finding 2), not from the route |
| simple | local `simple_task` from the second message of a conversation, 10 of 10 with the laptop on | latency or cost | on latency, yes: 1.12 s against 3.61 s; the local answers miss the quality floor (3 of 5 at 3 or more), and a first message goes to the cloud (finding 1) |

Read this way, the routing decision met its objective for three types (reasoning, privacy
and long) and for simple on latency; under the stricter rules of 7.3, two verdicts pass.

## 8. Cost (assumptions, no billing data)

No billing export or invoice was read; every figure below is an assumption or a list
price, and none of them changes between the two models except the per-turn lines.

| Item | Assumption | Per turn | Fixed |
| --- | --- | --- | --- |
| ChatGPT subscription (cloud model) | flat monthly fee; marginal cost USD 0 per turn within the plan's usage limits; each cloud turn uses plan quota (1 to 3 model calls per turn in the window by median) | USD 0 | the monthly fee, paid whether or not the agent uses it (amount not recorded in the repository) |
| Local Gemma | no per-token cost; electricity only: 30 W of extra laptop power while a local turn runs, USD 0.32 per kWh (both assumed, not measured) | 30 W x turn seconds / 3,600,000 x 0.32 at the Part B medians: USD 0.000003 for a simple turn (1.12 s), USD 0.000029 for a privacy turn (10.95 s), USD 0.000055 for a model-level reasoning answer (20.63 s) (results file, `perType.<type>.cost`) | keeping the laptop awake with the model loaded: 8 W extra for 24 h (assumed) = 0.192 kWh = USD 0.06 per day |
| Cloud Run instance, 1 vCPU and 2 GiB, always on | instance-based list prices of Tier 1 regions: USD 0.000018 per vCPU-second and USD 0.000002 per GiB-second | not per turn | USD 1.56 (CPU) + USD 0.35 (memory) = USD 1.90 per day, USD 57.02 per 30 days, USD 3.81 for the 48-hour window (about USD 0.07 per window turn), before any free tier |

Notes on the instance estimate:

- us-west2 is a Tier 2 region (Cloud Run locations page,
  https://docs.cloud.google.com/run/docs/locations, read 2026-11-17), and Tier 2 prices are
  higher, so the figures above are a lower bound.
- Gap: the Tier 2 instance-based prices were not read. The official pricing page
  (https://cloud.google.com/run/pricing) rendered no text for the agent on 2026-11-17,
  in two attempts, the second after the controlled run; the Tier 1 values above are the
  ones that web search results attribute to that page. The instance estimate is
  therefore a lower bound for us-west2.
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
  `planning/decisions/0074-start-the-window-on-the-frozen-m7-candidate.md`): the sandbox
  exposes no cgroup memory files, so the summed resident memory of the container's
  processes was read instead: 408 MiB at 70 s of
  uptime and 527 MiB (51 percent of 1 GiB) after three chat turns at 2.4 minutes. Hermes'
  session state grows with use over 48 hours, and an out-of-memory kill during the window
  would have cost a restart with a heartbeat gap close to the 180 s limit. The instance
  moved to 2 GiB at 2026-11-15T09:08Z, before the window started, with the same image.
- Later readings: 506,122,240 bytes (483 MiB) at 10.6 minutes of boot `c33ecb670cae`
  (resources line 09:30:01Z) and 504,188,928 bytes at 10.7 minutes of boot `244209144fe6`
  (`planning/evidence/m7-deployed-checks-20261115.json`, `resources.memory_in_window`);
  503.6 MiB of 2 GiB in `/health` at 2026-11-16T08:05Z, 22 h 44 min into the window
  (`planning/evidence/m7-window-check-20261116T0805Z.json`).
- Part B readings (`/health` before and after each agent run of section 7, boot
  `678bf7be7549` of the frozen build): 606,490,624 bytes before the first run (21:44Z)
  and 623,538,176 bytes after it, rising to 662,470,656 bytes after the last run
  (23:00Z), that is 578 to 632 MiB, 28 to 31 percent of 2 GiB, at 3.1 to 4.4 hours of
  uptime. On 1 GiB the same use would be 56 to 62 percent. Source: the run headers and
  footers in the scored run files that the results file lists.
- Reading: in the window the summed resident memory was about 24 percent of 2 GiB, and
  after about 4 hours of uptime on 2026-11-17 it was 28 to 31 percent; the peak before
  the change was 51 percent of 1 GiB. The summed resident memory counts shared pages
  once per process, so it is an upper bound.
- The peak over the whole window is not known: the supervisor's `resources` lines were
  not part of the export.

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

Part B, one laptop-on and one laptop-off turn per type, plus the first-message case of
finding 1 (lines of the results file, `perType.<type>.excerpts`, and for the simple
second messages of the scored run files `20261117T220439Z-on` and `20261117T225758Z-off`).
Shown fields: on a `route_decision` line the time, request, source, target, reason,
model, `estPromptTokens`, `localAvailable` and the task flags that are true; on a
`model_call` line the time, served model, latency, status and success; on a
`route_result` line the time, served model, reason, target, latency, failover, success
and `turnFinal`.

```text
simple, laptop on, second message (20261117T220439Z-on, S01)
{"estPromptTokens":10866,"kind":"route_decision","localAvailable":true,"model":"gemma4-a3:e2b-mlx","reason":"simple_task","requestId":"578841dc65ba4253b0592977a0d8dfc5","simple":true,"source":"api_server","target":"local","ts":"2026-11-17T22:04:42.526738Z"}
{"kind":"model_call","latencyMs":526,"servedModel":"gemma4-a3:e2b-mlx","statusCode":200,"succeeded":true,"ts":"2026-11-17T22:04:43.053451Z"}
{"failover":false,"kind":"route_result","latencyMs":526,"reason":"simple_task","servedModel":"gemma4-a3:e2b-mlx","succeeded":true,"target":"local","ts":"2026-11-17T22:04:43.053494Z","turnFinal":true}

simple, laptop off, second message (20261117T225758Z-off, S01)
{"estPromptTokens":10844,"kind":"route_decision","localAvailable":false,"model":"gpt-5.6-sol","reason":"simple_task_local_unavailable","requestId":"2f8c9ff572474fd686db3024d232eaab","simple":true,"source":"api_server","target":"cloud","ts":"2026-11-17T22:58:01.649512Z"}
{"kind":"model_call","latencyMs":2125,"servedModel":"gpt-5.6-sol","statusCode":200,"succeeded":true,"ts":"2026-11-17T22:58:03.775800Z"}
{"failover":false,"kind":"route_result","latencyMs":2125,"reason":"simple_task_local_unavailable","servedModel":"gpt-5.6-sol","succeeded":true,"target":"cloud","ts":"2026-11-17T22:58:03.775825Z","turnFinal":true}

simple, laptop on, first message (20261117T214404Z-on, S01; finding 1)
{"estPromptTokens":10950,"kind":"route_decision","localAvailable":true,"model":"gpt-5.6-sol","reason":"tool_task","requestId":"2ee6b3456a464e21b95b876d93e36625","source":"api_server","target":"cloud","toolTask":true,"ts":"2026-11-17T21:44:05.030383Z"}
{"kind":"model_call","latencyMs":2115,"servedModel":"gpt-5.6-sol","statusCode":200,"succeeded":true,"ts":"2026-11-17T21:44:07.146768Z"}
{"failover":false,"kind":"route_result","latencyMs":2116,"reason":"tool_task","servedModel":"gpt-5.6-sol","succeeded":true,"target":"cloud","ts":"2026-11-17T21:44:07.147398Z","turnFinal":true}

reasoning, laptop on (20261117T214404Z-on, R01)
{"estPromptTokens":10976,"kind":"route_decision","localAvailable":true,"model":"gpt-6.1-sol","reason":"reasoning_heavy","reasoningHeavy":true,"requestId":"0a27c7b7c1f94e568891734ebdc98b3e","source":"api_server","target":"cloud","toolTask":true,"ts":"2026-11-17T21:44:12.419608Z"}
{"kind":"model_call","latencyMs":3585,"servedModel":"gpt-6.1-sol","statusCode":200,"succeeded":true,"ts":"2026-11-17T21:44:16.004676Z"}
{"failover":false,"kind":"route_result","latencyMs":3586,"reason":"reasoning_heavy","servedModel":"gpt-6.1-sol","succeeded":true,"target":"cloud","ts":"2026-11-17T21:44:16.005237Z","turnFinal":true}

reasoning, laptop off (20261117T225149Z-off, R01)
{"estPromptTokens":10938,"kind":"route_decision","localAvailable":false,"model":"gpt-6.1-sol","reason":"reasoning_heavy","reasoningHeavy":true,"requestId":"a01cc397adec46f0991c017c5fc29b04","source":"api_server","target":"cloud","toolTask":true,"ts":"2026-11-17T22:52:02.119198Z"}
{"kind":"model_call","latencyMs":3486,"servedModel":"gpt-6.1-sol","statusCode":200,"succeeded":true,"ts":"2026-11-17T22:52:05.606482Z"}
{"failover":false,"kind":"route_result","latencyMs":3486,"reason":"reasoning_heavy","servedModel":"gpt-6.1-sol","succeeded":true,"target":"cloud","ts":"2026-11-17T22:52:05.606501Z","turnFinal":true}

privacy, laptop on (20261117T214404Z-on, P01)
{"estPromptTokens":10974,"kind":"route_decision","localAvailable":true,"model":"gemma4-a3:e2b-mlx","privacy":true,"reason":"privacy_sensitive","reasoningHeavy":true,"requestId":"9396491b34ae464a920db79538cdeb73","source":"api_server","target":"local","toolTask":true,"ts":"2026-11-17T21:44:21.314693Z"}
{"kind":"model_call","latencyMs":16452,"servedModel":"gemma4-a3:e2b-mlx","statusCode":200,"succeeded":true,"ts":"2026-11-17T21:44:37.767217Z"}
{"failover":false,"kind":"route_result","latencyMs":16453,"reason":"privacy_sensitive","servedModel":"gemma4-a3:e2b-mlx","succeeded":true,"target":"local","ts":"2026-11-17T21:44:37.767493Z","turnFinal":true}

privacy, laptop off (20261117T225149Z-off, P01)
{"estPromptTokens":10936,"kind":"route_decision","localAvailable":false,"model":"gpt-5.6-sol","privacy":true,"reason":"privacy_sensitive_local_unavailable","requestId":"4197ec0bb6b8462cb13369165745d93f","source":"api_server","target":"cloud","toolTask":true,"ts":"2026-11-17T22:52:10.886747Z"}
{"kind":"model_call","latencyMs":2043,"servedModel":"gpt-5.6-sol","statusCode":200,"succeeded":true,"ts":"2026-11-17T22:52:12.930266Z"}
{"failover":false,"kind":"route_result","latencyMs":2044,"reason":"privacy_sensitive_local_unavailable","servedModel":"gpt-5.6-sol","succeeded":true,"target":"cloud","ts":"2026-11-17T22:52:12.930790Z","turnFinal":true}

long, laptop on (20261117T214404Z-on, L01)
{"estPromptTokens":27461,"kind":"route_decision","localAvailable":true,"model":"gpt-6.1-sol","reason":"long_context","reasoningHeavy":true,"requestId":"77395489377e48b491820e0ebac9ef72","source":"api_server","target":"cloud","toolTask":true,"ts":"2026-11-17T21:44:43.274071Z"}
{"kind":"model_call","latencyMs":3558,"servedModel":"gpt-6.1-sol","statusCode":200,"succeeded":true,"ts":"2026-11-17T21:44:46.833228Z"}
{"failover":false,"kind":"route_result","latencyMs":3558,"reason":"long_context","servedModel":"gpt-6.1-sol","succeeded":true,"target":"cloud","ts":"2026-11-17T21:44:46.833248Z","turnFinal":true}

long, laptop off (20261117T225149Z-off, L01)
{"estPromptTokens":27423,"kind":"route_decision","localAvailable":false,"model":"gpt-6.1-sol","reason":"long_context","reasoningHeavy":true,"requestId":"e94092c415c14ad3bfba0dc3478e5f51","source":"api_server","target":"cloud","toolTask":true,"ts":"2026-11-17T22:52:18.302822Z"}
{"kind":"model_call","latencyMs":3096,"servedModel":"gpt-6.1-sol","statusCode":200,"succeeded":true,"ts":"2026-11-17T22:52:21.400144Z"}
{"failover":false,"kind":"route_result","latencyMs":3097,"reason":"long_context","servedModel":"gpt-6.1-sol","succeeded":true,"target":"cloud","ts":"2026-11-17T22:52:21.402718Z","turnFinal":true}
```

The long-context decisions show the cut of finding 2: 27,461 and 27,423 estimated
tokens at the router for documents of about 40,100 estimated tokens as sent.

## 12. Limits and open items

- T-ROUTE-22, the pre-freeze measurement, never ran before the freeze. The controlled run
  of section 7 took place after the freeze and after the window, on the frozen build
  (build id `ea440a929c8f` and the frozen image digest in every agent run header), so no
  routing rule can change in response to it, and the T-DOC-04 clause "the verdicts agree
  with the pre-freeze measurement T-ROUTE-22" cannot be shown. The verdict rules of
  section 4.3 use the objectives of T-ROUTE-22.
- Two behaviours of the deployed agent found by the run are not fixed, because the agent
  stays frozen until regrades close: a simple first message goes to the cloud as
  `tool_task` (finding 1), and a long pasted message is cut to about its first 64,000
  characters, so a question at its end is lost (finding 2). Both are disclosed with their
  evidence in `planning/evidence/m8-routing-first-turn-20261117.json` (branch
  `a3/m8-acceptance-runs`).
- Two verdicts fail on the quality floor: simple (local 3 of 5 at 3 or more) and long
  (cloud 4 of 10, caused by the cut). Read on the routing decision alone, the decision
  met its objective for three types and for simple on latency (section 7.5).
- Quality was scored by one scorer, an agent (the role the sheet records), on the blind
  sheet; there is no second rater.
- Local `reasoning` is measured at model level only (no Hermes system prompt, no tools,
  no network); local `long` is not measured, by design of the router's prompt budget.
- One run per laptop state on one evening; 10 or 20 samples per group, so each p95 is the
  largest value of its group. Client latency includes the internet path from the laptop
  to us-west2; the server latency of the `web_request` line does not.
- No measured turn called a tool: every agent turn was a single model call, although the
  tool definitions were attached on every route except a local `simple_task` turn.
- The first warm-up attempt (`20261117T220134Z-on`) and the smoke runs are not used
  (section 4.2).
- The cost figures use assumptions and list prices; the Tier 2 instance price is a gap
  (section 8).
- The activity ledger's route field disagrees with the routing log on the 3 local turns
  of the window (section 5).
- The memory peak over the whole window is not known (section 10).

## 13. T-DOC-04 checklist

| Clause | Where | State |
| --- | --- | --- |
| At least 3 task types the router routes between | sections 1, 3, 7 | 4 types measured; simple and privacy are routed between the models by laptop state (simple from the second message of a conversation) |
| At least 10 measured turns per type per model, median and p95 | section 7.1 | met through the agent for simple and privacy (10 per model), for the cloud in reasoning (20) and long (20); local reasoning 10 at model level; local long not applicable |
| Measured local latency stated | sections 5, 6, 7.1 | stated: a full local agent turn with tools 10.95 s median (privacy), a local simple turn 1.12 s |
| Quality scores for at least 5 samples per type on a fixed rubric | sections 4.4, 7.2 | met: 55 scored samples, at least 5 per type and model measured; scorer an agent |
| Cost section with assumptions | section 8 | stated; the Tier 2 instance price is a stated gap |
| Per type: decision, objective, both models' latency, quality, cost, verdict, routing log excerpt | sections 1, 7, 11 | stated for all 4 types; long has no local measurement by design |
| Verdicts agree with T-ROUTE-22 | section 12 | cannot be shown: T-ROUTE-22 never ran, and the controlled run came after the freeze |
| Thinking setting | section 9 | stated |
| Memory allocation and its measured reason | section 10 | stated, with readings from the controlled run |

## 14. Sources

Evidence (immutable once recorded):

- `planning/evidence/m9-performance-window-20261117T092509Z.json`: Part A results,
  written by `scripts/m9_performance.py window`.
- `planning/evidence/m9-performance-prompt-set-20261117.json`: the fixed prompt set,
  rubric and verdict rules of Part B, written by `scripts/m9_performance.py prompts`.
- `planning/evidence/m9-performance-results-20261117T230231Z.json`: Part B results,
  written by `scripts/m9_performance.py report` from the five scored run files it lists
  with their SHA-256 (git-ignored, under `.artifacts/m9/perf/`).
- `planning/evidence/m8-routing-first-turn-20261117.json` (branch
  `a3/m8-acceptance-runs`): the first-turn routing and long-input cut findings.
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
