# M2: Native Local HTTP Agent and Memory

Historical M2 guide: current production launch defaults to M3 all-server mode.
Use [the M3 guide](M3_MCP_INTEGRATIONS.md) for the current application.
Commands below explicitly select `A1_MCP_MODE=off` to reproduce M2 behavior.

M2 implements the local HTTP and memory milestone. The actual production entry
point passed the [bounded live probe](evidence/m2-http-local-20260925.json).
This guide is standalone: run all commands from the Assignment 1 directory.
No semester root, Git checkout, Docker daemon, or GCP project is needed.

## Setup and launch

Use Python 3.13.15 and uv 0.12.18, then install the locked environment:

```sh
uv sync --locked --dev
```

For a new setup only, copy `.env.example` to `.env`, privately enter the OpenAI
credential, and run `chmod 600 .env`. Preserve an existing `.env`. Never paste a
credential into a command, report, screenshot, or committed file. The M2 runtime
uses only named OpenAI/local runtime settings; Tavily and GCP settings are unused.

```sh
A1_MCP_MODE=off uv run --frozen python main.py
```

The service defaults to `http://127.0.0.1:8080` with one worker. Stop it with Ctrl-C.
The provider clients and log handler close during normal application shutdown.
FastAPI creates one compiled graph and native `InMemorySaver` in its lifespan;
requests reuse them. The launcher does not recreate memory for each request.

In a second terminal:

```sh
curl -sS http://127.0.0.1:8080/health
curl -sS http://127.0.0.1:8080/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"Remember my public project label is Orion.","session_id":"demo-a"}'
curl -sS http://127.0.0.1:8080/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"What project label did I give you?","session_id":"demo-a"}'
```

Successful chat responses contain exactly `{"response":"..."}`. Generated
`X-Request-ID` and `X-Instance-ID` headers correlate requests with local metadata.
`Cache-Control: no-store` is included. `/health` reports readiness, instance
identity, tool mode, and MCP integration availability without a provider request.
It reports `degraded` when an integration is unavailable and returns 503 only when
a local stdio child has failed (ADR 0021, 0023); it does not prove credential access.
Interactive local API documentation is available at `/docs`.

The configured `gpt-5.6-sol` model passed actual HTTP verification. Other syntactically
valid model IDs are not automatically verified. This service uses the Responses API
with bounded output and no SDK retries. Provider charges apply to valid requests.

## Memory and concurrency behavior

`session_id` becomes the native LangGraph `thread_id`. The graph receives the
successful human/assistant history plus the new query; a valid completed model
answer appends that pair. Provider failures, timeout, incomplete output, or an
unsupported tool/non-text reply do not enter the successful message history.
Native checkpoints can retain a failed pending query in RAM, but it is not sent as
successful prior history on the next turn. No custom dictionary stores chat history.

Same-session requests are serialized. Different sessions may run concurrently
within the global limit. Admission occurs before reading `/chat` request bodies;
excess requests get a controlled response without starting a provider call. Waiting
for a session lock counts toward the graph request deadline and admission capacity.

Memory lasts only within this process. Restart clears all sessions; reaching a cap
rejects excess work without silently dropping another session. A full conversation
can use a new ID if session capacity remains; at total capacity, restart the local
service to reset it. There is no delete/reset endpoint in M2.

Session IDs are caller-selected labels, not authentication. Anyone who can reach
the service and knows an ID can address that conversation. Keep the M2 service
bound to loopback. Instance scaling, grading access, and cloud behavior are future
M6 acceptance. Native checkpoint history retains intermediate snapshots; count
limits below are not a proven memory-byte budget. M5 will review the complete
application's resource bounds after MCP integration.

## Configuration and limits

Environment values override the same names in the assignment-local `.env`, and an
empty value at either level means the default (ADR 0023). Interpolation is disabled, unknown fields are ignored, and invalid settings stop
startup with a static explanation. `.env` symlinks are rejected. Real credentials
remain local and ignored. These defaults are intentional bounded local behavior:

| Setting or limit | Default | Accepted range or behavior |
| --- | --- | --- |
| `OPENAI_MODEL` | `gpt-5.6-sol` | Valid GPT/o model identifier, at most 100 characters; availability requires verification |
| `HOST` | `127.0.0.1` | `127.0.0.1`, `::1`, or `0.0.0.0`; retain loopback for local use |
| `PORT` | `8080` | 1-65535 |
| `A1_MAX_SESSIONS` | 128 | 1-256; idle sessions expire (next row) |
| `A1_SESSION_IDLE_SECONDS` | 1800 | 60-86400; a session idle this long is forgotten when the next request is admitted (ADR 0023) |
| `A1_MAX_TURNS` | 32 | 1-64 successful turns per session |
| Attempts per session | 64 | Twice the configured turn limit, including failed model/graph attempts |
| `A1_MAX_CONCURRENT_REQUESTS` | 8 | 1-16 admitted chat requests |
| `A1_MAX_OUTPUT_TOKENS` | Unset (no limit) | Optional 64-32768; a text answer stopped at an output maximum is returned with a truncation notice (ADR 0018, ADR 0020) |
| `A1_MODEL_TIMEOUT_SECONDS` | 120 | 1-300; provider transport timeout (ADR 0020) |
| `A1_REQUEST_TIMEOUT_SECONDS` | 180 | 1-600; covers session lock wait and graph/model execution; must cover model timeout (ADR 0020) |
| Body read deadline | 10 seconds | Separate from graph deadline, before payload validation |
| HTTP body | 32768 bytes | Larger requests rejected before JSON validation |
| `query` | 1-4096 characters | Nonblank string, surrounding whitespace trimmed |
| `session_id` | 1-128 characters | First ASCII letter/digit, then letters/digits, dot, underscore, or hyphen |
| Successful answer | No limit by default | Empty or unsupported answers rejected; an explicit output budget limits length (ADR 0020) |
| Runtime logs | About 6 MB per process destination | 2 MB per file, two rotated backups; record-level rollover |

Body and graph deadlines are separate: the default admitted request can spend up
to 10 seconds receiving its body and then up to 180 seconds waiting/executing the
graph. There are no automated model retries. A client retry may incur another
provider request; client cancellation does not establish zero provider billing.

## Controlled errors and recovery

Errors use `{"error":{"code":"...","message":"...","request_id":"..."}}`.
Messages are static English and do not expose submitted text or provider exception
bodies. Validation rejects unknown fields and wrong types.

| HTTP status | Examples | Local recovery |
| --- | --- | --- |
| 413 | `request_too_large` | Shorten the body |
| 415 | `unsupported_media_type` | Send `application/json` |
| 422 | `invalid_request` | Correct the two required string fields and size limits |
| 409 | `session_full`, `session_attempt_limit` | Use a fresh session if capacity allows |
| 503 | `service_busy`, `session_capacity` | Wait for admitted work, or restart locally when total capacity is full |
| 503 | `model_unavailable`, `agent_unavailable` | Check local configuration/provider availability privately; preserve the request ID |
| 502 | `model_failure`, `invalid_model_response`, `incomplete_model_response`, `response_too_large` | Inspect safe metadata; reduce complexity or review the configured model/output limit |
| 504 | `model_timeout`, `request_timeout` | Retry deliberately if appropriate; repeated failures need diagnosis |
| 500 | `internal_error` | Retain the generated ID and investigate without dumping sensitive state |

The unchanged session history is usable after a failed turn until an explicit
capacity/attempt cap is reached. HTTP 404/405 responses also use a safe error shape.
A timeout/error never proves that the provider incurred no charge.

## Logging and privacy

With `A1_LOG_DESTINATION=stdout` (the Cloud Run default, ADR 0021) the same records
go to stdout and no files are written. Otherwise the runtime writes
`.artifacts/runtime-logs/events.jsonl` and at most
two rotated backups. New log files use mode 0600 and the created log directory uses
0700. Symlink log paths are rejected. `.artifacts/` is excluded from Git, build and
submission contexts by existing ignore policies.

Records contain time, generated instance/request IDs, a process-salted session tag,
status/error code, duration, model name, token counts when available, and zero tool
calls for M2. They exclude raw session IDs, queries, answers, credentials, provider
exception text, and hidden reasoning. No Uvicorn access log is enabled. OpenAI,
HTTP client and tracing-library diagnostics are suppressed; framework remote
tracing is explicitly disabled. Do not enable verbose/debug logging with real data.

The model still receives the conversation for inference. `store=False` disables
Responses application-state storage; it is not a promise of universal zero data
retention. The native in-memory checkpointer contains conversation text. Metadata
logging limits do not change those facts. Runtime metadata is operational evidence;
the curated English `planning/` reports are the versioned submission evidence.

## Repeatable verification

Ordinary tests are offline and use explicitly injected model doubles:

```sh
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
uv lock --check
python3 scripts/workflow.py check
```

Strict typing covers `app`, `main.py`, and the M1/M2 probes. Tests include native
checkpoint retention/isolation, concurrent session handling, failed-turn recovery,
HTTP admission before slow body intake, validation/error privacy, provider options,
log rotation permissions, and probe process cleanup. Their fake model responses do
not count as real provider/MCP integration evidence.

The optional paid acceptance command below launches the actual `main.py` on an
unused loopback port and stops only its own process tree afterward. It reserves a
new evidence file before launch, rejects replacement/symlink destinations, sends
seven validation cases before at most six model requests, and does not retry. Use
a fresh descriptive output name each time; existing evidence is immutable.

```sh
uv run --frozen python scripts/workflow.py run --label m2-real-local-http -- \
  uv run --frozen python -m scripts.verify_m2 --online \
  --output planning/evidence/m2-http-new-run.json
```

The recorded M2 run passed two interleaved public-marker store/recall sequences,
a fresh-session isolation check, and a general HTTP question. All six calls used
`gpt-5.6-sol`, totaling 744 input and 126 output tokens, with no tools. Probe answers
and raw marker/session values are omitted from reports; boolean checks, instance
identity, versions, source hashes, counts, and cleanup outcomes are retained.
Exact marker recall is bounded evidence, not broad conversational-quality coverage.

After that live run, `app/provider.py` and `app/api.py` received a lifecycle-only
fix: an async factory closes partially initialized clients on startup failure.
Provider request options and inference behavior did not change. Preserve the live
report's original source hashes. The final code passed updated offline tests and
[assignment-only reproduction](evidence/m2-standalone-20260925.json), including actual
SDK startup and graceful shutdown without paid inference. The standalone suite
passed 146 tests and 71 subtests; it skipped only the semester-root ignore-policy
mirror test, which is deliberately inapplicable without the parent repository.
The first reproduction attempt's incorrect signal-exit assertion is retained in
[a separate failed-verifier record](evidence/m2-standalone-first-attempt-20260925.json).

No Docker build, cloud operation, or remote MCP call is part of this command.
Future M3-M5 add the real tools and full behavior/error/security acceptance.
See [ADR 0010](decisions/0010-native-local-http-memory.md),
[requirements](REQUIREMENTS.md), and [test plan](TEST_PLAN.md).
