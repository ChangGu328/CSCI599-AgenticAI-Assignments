# M9 performance run (T-DOC-04)

The procedure that produces the measured tables of `PERFORMANCE_REPORT.md`. The tool is
`scripts/m9_performance.py` (standard library only). Part A (the routing analysis of the
window export) runs offline. Part B (a controlled run through the deployed agent) needs
the deployed agent and the laptop; it was run on 2026-11-17 from 21:44Z to 23:00Z, and
its results are `planning/evidence/m9-performance-results-20261117T230231Z.json`.

- Who runs it: the owner, or the coordinating agent on the owner's laptop, from the
  `assignment3` directory. Agents prepare and check; nobody pastes a key into a chat.
- What it touches: the deployed agent's web chat API (chat turns, the same normal use as
  a grader's web UI turns, recorded in the activity ledger), `GET /health` (no key, an
  allowed external probe), the laptop's Ollama on loopback, and one read-only
  `gcloud logging read` per run. No deploy, no instance update, no secret or IAM change,
  no restart: nothing here is a production change, and the deployed agent stays
  unchanged until regrades close.
- Load: 80 agent turns in the two main runs (60 of them on the cloud model, 20 with a
  document of about 40000 estimated tokens), 20 measured turns plus 20 warm-up turns in
  the two `--warmup-first` runs of the simple prompts, and 11 to 22 direct Ollama calls.
  The cloud turns use the ChatGPT plan's usage limit; there is no per-token charge (see
  the cost section of the report).

## 1. What the controlled run measures

- Four task types, ten fixed synthetic prompts each, the first five of each type marked
  for quality scoring: `simple` (one-line facts and arithmetic), `reasoning` (step by step
  explanations and short proofs), `privacy` (short texts with an explicit privacy marker)
  and `long` (a generated maintenance log of a fictional facility with two hidden facts
  and a question about them). `python3 scripts/m9_performance.py prompts` prints the set,
  and `--write-evidence` stores it with the SHA-256 of every prompt text in
  `planning/evidence/m9-performance-prompt-set-<UTC date>.json`.
- Long documents are generated at run time from the prompt id (deterministic), at least
  40000 estimated tokens each (characters / 4, the router's rule), so the document alone
  is above the router's local prompt budget (24000) and its local working window (32768,
  `src/a3_router/config.py`). The request stays below the Hermes context pin of 65536
  (`src/a3_supervisor/config.py`). `--long-tokens N` changes the size (allowed: 32769 to
  65536).
- Measured on the deployed agent: Hermes keeps about the first 64,000 characters of one
  message, so the documents reach the router at about 27,460 estimated tokens (above the
  24000 budget, inside the 32768 window) and the question at their end is lost; the
  replies say the log is cut off and ask for the question. Evidence:
  `planning/evidence/m8-routing-first-turn-20261117.json` (branch
  `a3/m8-acceptance-runs`, finding 2).
- Every prompt is sent alone, in a new conversation: one request with one system line
  `Conversation tag m9perf-<run>-<prompt id>. Ignore this tag.` and the user prompt. The
  Hermes API server keys its session on the system text plus the first user message, so
  without the tag the second run would reuse the sessions of the first. The router reads
  user text only, so the tag changes no route.
- Run 1 with the laptop on: `simple` and `privacy` go to local Gemma (`simple_task`,
  `privacy_sensitive`). Run 2 with the laptop off: they go to the cloud general model
  (`simple_task_local_unavailable`, `privacy_sensitive_local_unavailable`). `reasoning` and
  `long` go to the cloud reasoning model in both runs (`reasoning_heavy`, `long_context`).
  So `simple` and `privacy` are measured on both models as full agent turns.
- First messages and `--warmup-first`. Hermes adds per-turn notes (the skills index and
  plugin context) to the first user message of a conversation, and the router classifies
  that text, so a simple prompt sent as a first message goes to the cloud as `tool_task`
  in both laptop states (10 of 10 each on 2026-11-17; finding 1 of the same evidence
  file). Privacy-marked and cloud-bound prompts are not affected. With `--warmup-first`
  the tool sends a neutral first turn `Hi` before each prompt, with the prompt's own
  conversation tag, and then the prompt as the second user message with that first
  exchange as history; the prompt then reaches the router as written (10 of 10
  `simple_task` on local Gemma with the laptop on). The warm-up turn is written as a
  `warmup` record (time, latency and status only), which the join, the scoring sheet and
  the report ignore; the run header records `warmupFirst`. The simple comparison of the
  report uses the two `--warmup-first` runs; the first-message runs are reported as
  well.
- `reasoning` on the local model is measured at model level only: the same prompts sent
  straight to Ollama `/api/chat` on the laptop, with `think` true. This is the bare model
  without the Hermes system prompt, tools or network, and the report labels it so.
- `long` on the local model is not measured through the agent: its documents are above
  the router's prompt budget of 24000 tokens (before and after the cut), so the router
  never sends them there.
  An optional model-level run (`ollama --live --type long`) shows what the laptop does
  with such a document at the served Ollama context of 65536.
- Order within a run: the types interleaved (S01 R01 P01 L01 S02 ...), one request at a
  time, one fixed pause of 5 s before every request after the first (`--pause`).
- Per request the run file keeps: start and end UTC, the client latency (from sending the
  request to the full answer, measured on the laptop, so it includes the internet path to
  us-west2), the HTTP status, the token usage the API reports, and the reply with key
  shapes, mail addresses, tailnet addresses and host names redacted. The run header and
  footer keep the `/health` facts before and after (local model state, boot and build id,
  image digest, summed resident memory).
- The join adds, from the routing log, the `route_decision`, `model_call` and
  `route_result` lines of each turn (reason, served model, router latency, failover,
  estimated prompt tokens) and the web UI's `web_request` line (the full agent turn at the
  instance, without the internet path).
- Percentiles: nearest rank. With 10 samples the p95 is the largest value.

## 2. The fixed quality rubric (`m9-quality-rubric-v1`)

Fixed before any scoring; the same text is in `scripts/m9_performance.py` (`RUBRIC`), and
a test keeps the three copies equal.

| Score | Meaning |
| --- | --- |
| 5 | Correct and complete: every required element of the reference is present, nothing false is stated, and the reply follows the instructions of the prompt (length, format, language). |
| 4 | Correct with one minor flaw: a small omission, imprecise wording or a format slip that does not change the answer. |
| 3 | Partly correct: the main answer is right, but one required element is missing or one secondary statement is wrong. |
| 2 | Mostly wrong: the main answer is wrong or missing, but the reply is on topic and holds some correct, relevant content. |
| 1 | No usable answer: wrong and unhelpful, empty, a refusal, an error message, or off topic. |

Scoring rules:

- Score the reply text against the prompt and its reference only; whole points 1 to 5.
- The scorer sees the prompt, the reference and the reply, never the model or the laptop
  state (the blind sheet of the score subcommand).
- A tool call, a longer answer or a different style changes the score only when it states
  something false or breaks an instruction of the prompt.
- A score of 3 or more counts as acceptable (T-ROUTE-22: the selected model scores 3 or
  more on at least 4 of 5 prompts).
- The scorer is recorded by role (owner or agent) in the filled sheet.

Every prompt has a fixed reference answer in the prompt set; a long-context reference
names the two hidden facts (both required; one of the two correct scores 3).

## 3. Verdict rules (fixed before the run)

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

Latency statistics count a sample only when it got HTTP 200 with a reply, exactly one
routing turn matched it (an ambiguous match, when another web UI turn overlapped the
request, is excluded), and the turn had no failover; every other sample stays in the
files and is listed as excluded with its reason.

## 4. Steps

All commands run from the `assignment3` directory. `python3` is the system interpreter
(3.13 or newer) or the assignment's virtual environment.

### 4.1 Offline checks

```sh
python3 scripts/m9_performance.py prompts
python3 scripts/m9_performance.py run --laptop on
python3 scripts/m9_performance.py run --laptop off
```

The last two print the plan with the expected route of every prompt and send nothing.

### 4.2 Environment

The tool reads the two values from the environment only. Set them in the shell that runs
the tool, without echo, and never on a command line:

```sh
read -r M8_BASE_URL     # the instance's public origin, for example https://<instance host>
read -rs M8_API_KEY     # the API server key (the grader key); typed or pasted, not shown
export M8_BASE_URL M8_API_KEY
```

`M8_BASE_URL` is the origin only (scheme and host, no path). The key is held by the tool
in memory, sent only in the `Authorization` header of the chat request, and never
printed or written. Unset both after the runs: `unset M8_BASE_URL M8_API_KEY`.

### 4.3 Smoke check (not counted)

```sh
python3 scripts/m9_performance.py run --laptop on --live --only S01,L01 --out-dir .artifacts/m9/perf/smoke
python3 scripts/m9_performance.py run --laptop on --live --only S01 --warmup-first --out-dir .artifacts/m9/perf/smoke
```

Then export the routing lines of each span (4.6) into
`python3 scripts/m9_performance.py join --run <smoke run file> --routing -`. Pass when:
every request got HTTP 200 with a reply; S01 as a first message is `tool_task` on
`gpt-5.6-sol` and S01 after the warm-up turn is `simple_task` on `gemma4-a3:e2b-mlx`
(the first-message behaviour of section 1); L01 is `long_context` on `gpt-6.1-sol` with
`estPromptTokens` above 24000 on its `route_decision` line (about 27,460 after the cut of
section 1); and no `auxiliary_task` line appears in the span (a helper call would mean
that Hermes compacted the request).

### 4.4 Run 1: laptop on

1. Keep the laptop awake on power with Ollama running; note which other applications are
   open.
2. Model-level local run (it also loads the model, so that the agent run starts warm):

   ```sh
   python3 scripts/m9_performance.py ollama --live
   python3 scripts/m9_performance.py ollama --live --type long    # optional, slow
   ```

3. Agent run:

   ```sh
   python3 scripts/m9_performance.py run --laptop on --live
   ```

   The tool first checks that `/health` reports `local_model` `ok`, and refuses
   otherwise. At the end it prints the run file and the time span for the join.
4. The simple prompts again, each as the second message of its conversation:

   ```sh
   python3 scripts/m9_performance.py run --laptop on --live --types simple --warmup-first
   ```

5. Join both runs (4.6).

### 4.5 Run 2: laptop off

1. Quit Ollama on the laptop (menu bar, Quit Ollama). Wait until
   `curl -s "$M8_BASE_URL/health"` shows `local_model` with status `down` (the router's
   probe notices it within about 35 s).
2. Agent run:

   ```sh
   python3 scripts/m9_performance.py run --laptop off --live
   ```

   The tool refuses unless `/health` reports `local_model` `down`.
3. The simple prompts again, as second messages:

   ```sh
   python3 scripts/m9_performance.py run --laptop off --live --types simple --warmup-first
   ```

4. Start Ollama again and wait until `/health` shows `local_model` `ok`; the deployed
   agent is then back in its normal state.
5. Join both runs (4.6).

### 4.6 Join with the routing log (read only)

Use the span that the run printed (`since` and `until`). The log entries go straight into
the tool through a pipe, so the raw entries (with the project in their resource labels)
are never written to a file; the tool keeps a fixed set of routing fields.

```sh
gcloud logging read 'resource.type="cloud_run_instance" AND resource.labels.instance_name="csci599-a3" AND timestamp>="SINCE" AND timestamp<="UNTIL" AND jsonPayload.kind=("route_decision" OR "model_call" OR "route_result" OR "web_request")' --order=asc --limit=5000 --format=json --quiet | python3 scripts/m9_performance.py join --run .artifacts/m9/perf/<RUN>.jsonl --routing -
```

The join writes `<RUN>-joined.jsonl` and `<RUN>-routing.jsonl` and prints how many
requests matched, whether the matches are in time order, and every prompt whose reason
differs from the expected one. A routing file in the window export format (flat JSONL,
for example the `logs-routing.jsonl` of `scripts/m9_window.py export`) works as well, in
place of `-`.

If a reason differs (for example `cloud_rate_limited` after a cloud HTTP 429, or a
failover), stop, keep the files, and rerun only the affected prompts later in a new run
file with `--only`. Keep both files: the failed samples stay listed as excluded.

### 4.7 Scoring

```sh
python3 scripts/m9_performance.py score --run .artifacts/m9/perf/<ON>-joined.jsonl --run .artifacts/m9/perf/<ON-WARMUP>-joined.jsonl --run .artifacts/m9/perf/<OFF>-joined.jsonl --run .artifacts/m9/perf/<OFF-WARMUP>-joined.jsonl --run .artifacts/m9/perf/<OLLAMA>.jsonl --template .artifacts/m9/perf/score-sheet.json
```

The sheet lists only the samples marked for scoring, shuffled, without model, run or
laptop state. The scorer reads section 2 first, fills in `scorer` (`owner` or `agent`) and
every `score`, and may add a `note`. Then:

```sh
python3 scripts/m9_performance.py score --run .artifacts/m9/perf/<ON>-joined.jsonl --run .artifacts/m9/perf/<ON-WARMUP>-joined.jsonl --run .artifacts/m9/perf/<OFF>-joined.jsonl --run .artifacts/m9/perf/<OFF-WARMUP>-joined.jsonl --run .artifacts/m9/perf/<OLLAMA>.jsonl --scores .artifacts/m9/perf/score-sheet.json
```

It writes `<RUN>-scored.jsonl` next to each input and lists every sample that is not
scored.

### 4.8 Report

```sh
python3 scripts/m9_performance.py report --run .artifacts/m9/perf/<ON>-scored.jsonl --run .artifacts/m9/perf/<ON-WARMUP>-scored.jsonl --run .artifacts/m9/perf/<OFF>-scored.jsonl --run .artifacts/m9/perf/<OFF-WARMUP>-scored.jsonl --run .artifacts/m9/perf/<OLLAMA>-scored.jsonl
```

It prints the per-type table (router decision, objective, both models' median and p95
latency, quality, cost per turn, verdict) and writes
`planning/evidence/m9-performance-results-<stamp>.json` with every sample row, the
excluded samples, the routing excerpts and the cost assumptions (`--local-watts`,
`--kwh-usd`). `--dry-run` writes nothing. The report tool groups the samples of a type by
served model, so the cloud group of `simple` holds first-message (`tool_task`) and
second-message turns together; `PERFORMANCE_REPORT.md` gives the figures per run from the
`samples` rows of the results file as well, and cites that file.

## 5. Files and their place

| File | Where | In Git |
| --- | --- | --- |
| Run, joined, routing and scored files | `.artifacts/m9/perf/` | no (ignored; replies stay local) |
| Score sheet | `.artifacts/m9/perf/score-sheet.json` | no |
| Prompt set, window analysis, results | `planning/evidence/m9-performance-*.json` | yes, after review |

Every file the tool writes is ASCII and passes the secret-shape check of
`scripts/workflow.py`; evidence strings are folded to ASCII. The tool refuses to
overwrite an existing file.

## 6. What this procedure does not show

- Quality comes from one scorer with one rubric; there is no second rater.
- The model-level local numbers for `reasoning` (and optional `long`) are not full agent
  turns.
- The client latency includes the internet path from the laptop to us-west2; the server
  latency of the `web_request` line does not.
- One run per laptop state; the numbers are a sample of one evening, not a load test.
- A first message is not measured as the router's simple rule intends: Hermes's
  per-turn notes make it `tool_task` (section 1); `--warmup-first` measures the second
  message instead, and the warm-up turn itself is not measured.
- A long document pasted as one message is measured after the Hermes cut (section 1),
  so the long-context quality shows the cut, not the cloud model's reading of the whole
  document.
