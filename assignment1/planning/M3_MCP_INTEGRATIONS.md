# M3: Three Real MCP Integrations

M3 was reverified after replacing the original local third server with the
community Open-Meteo weather MCP. The native application discovers and
calls Filesystem MCP, the pinned Open-Meteo MCP package, and Tavily hosted MCP.
The replacement offline, online, production HTTP, and standalone reports passed.
Earlier M3 reports remain immutable
historical evidence for the superseded server and do not verify this design.

No container or GCP project is required. Native local acceptance remains the gate
before M5C containerization and M6 cloud setup. Run commands from the assignment
directory.

## Setup and launch

Use Python 3.13.15, uv 0.12.18, Node 24.21.0, and npm 11.19.0. Activate Node through
your version manager or the verified official distribution described in
[M1 setup](M1_COMPATIBILITY.md#independent-setup). The `.node-version` file does not
switch Node automatically. On the existing macOS ARM64 development installation:

```sh
export PATH="$PWD/.artifacts/runtime/node-v24.21.0-darwin-arm64/bin:$PATH"
```

Other machines must install their matching official archive or version-manager
runtime. A startup guard rejects a Node version different from `.node-version`.

```sh
node --version
npm --version
uv sync --locked --dev
npm ci --ignore-scripts
```

The lockfile installs `open-meteo-mcp-server@2.5.0` from the npm registry. Runtime
starts its already-installed `dist/index.js` entry point directly. It never invokes
`npx`, `@latest`, or a user-selected executable. The package requires no weather API
key. A real forecast call still requires outbound access to Open-Meteo.

For a new setup only, copy `.env.example` to `.env`, privately configure
`OPENAI_API_KEY` and `TAVILY_API_KEY`, and run `chmod 600 .env`. Preserve an existing
file; never put keys in command arguments, URLs, reports, or Git. Open-Meteo has no
secret setting. Named environment values override local `.env` values without
interpolation; an empty value at either level means the default (ADR 0023). No GCP values are used.

```sh
uv run --frozen python main.py
```

The default address is `http://127.0.0.1:8080`. Stop with Ctrl-C. Startup creates a
temporary note snapshot, starts Filesystem and Open-Meteo as separate local stdio
processes, connects to Tavily in `all` mode, and discovers each server's real tools.
Startup discovery does not make a weather API request. Shutdown closes MCP sessions,
subprocesses, provider clients, and logging resources.

```sh
curl -sS http://127.0.0.1:8080/health
curl -sS http://127.0.0.1:8080/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"Read session-memory.md and summarize its checkpoint advice.","session_id":"m3-demo"}'
```

`POST /chat` retains the M2 contract: exactly `query` and `session_id` in the
request, and `{"response":"..."}` on success. The instance/request correlation
headers and controlled error format are unchanged. `/health` does not call the
model, Tavily, or the weather API; successful startup discovery is not proof of
later network availability. It reports each integration's availability and status
`degraded` when one is unavailable. It returns 503 only when a local stdio child
failed; an unavailable Tavily, whether discovery failed at startup or three
consecutive calls failed, is reported with HTTP 200 (ADR 0023). Startup gives each
server three discovery attempts (ADR 0021); only a local server failure stops it. See [the M2 contract and limits](M2_LOCAL_SERVICE.md)
for shared HTTP behavior.

## Modes and budgets

| Setting | Default | Behavior |
| --- | --- | --- |
| `A1_MCP_MODE` | `all` | Filesystem and Open-Meteo stdio plus Tavily; Tavily key required |
| `A1_MCP_MODE=local` | Explicit override | Filesystem and Open-Meteo only; weather calls still use the public internet |
| `A1_MCP_MODE=off` | Explicit override | Historical M2 no-tool mode; no Node or Tavily requirement |
| `A1_MAX_TOOL_CALLS` | Unset (no limit) | Optional 1-64 total calls per turn (ADR 0020) |
| `A1_MAX_MODEL_CALLS` | Unset (no limit) | Optional 2-65; at least tool limit plus one when both are set |
| Tavily calls | No count cap | Basic search, 1-3 results per call; bounded by the turn deadline |
| Tool execution | 20 seconds | Also bounded by the whole-turn deadline |
| `A1_REQUEST_TIMEOUT_SECONDS` | 180 | Covers session wait and model/tool loop; accepted up to 600 |
| `A1_MAX_OUTPUT_TOKENS` | Unset (no limit) | Optional 64-32768 per model request; no SDK retries |

`local` and `off` are development modes and do not establish three-server
acceptance. Ordinary tests use injected model doubles and real local MCP discovery;
they make no paid model call, Tavily search, or live weather request. Model/tool
limits constrain each turn, not total account spending.

## Tools and trust boundaries

| Exposed name | Inputs | Source and restrictions |
| --- | --- | --- |
| `filesystem_read_text_file` | `path` | Exact enum of bundled note basenames; no arbitrary path, writes, or directory operations |
| `weather_geocode_location` | `name`, optional `count`, optional `country_code` | Public place name, 2-100 characters; at most five results; optional two-letter country code |
| `weather_get_forecast` | `latitude`, `longitude`, optional `forecast_days`, optional `temperature_unit` | Coordinates in valid ranges; 1-7 days; Celsius or Fahrenheit; fixed current/daily fields |
| `tavily_search` | `query`, optional `max_results` | Query 1-400 characters, results 1-3; fixed hosted HTTPS endpoint |

MCPAdapter imports real discovered tools. The installed weather package currently
advertises seventeen tools, including upstream `geocoding` and `weather_forecast`;
the application exposes only the two narrower wrappers above. The gateway translates
validated wrapper inputs to the upstream schemas and reconstructs bounded outputs
from an explicit field allowlist. Forecast requests fix the timezone behavior,
weather variables, best-match model, wind and precipitation units, and time format.
Callers cannot choose an upstream tool, executable, API endpoint, request header,
or arbitrary upstream parameter.

The model receives restrictive wrapper schemas and descriptions. It can answer
without a tool or use geocoding coordinates in a dependent forecast call. Production
uses automatic tool choice and never keyword routing. Invalid names, fields, IDs,
schema values, non-finite numbers, oversized responses, budget exhaustion, and
invalid final answers fail with controlled outcomes.

Filesystem receives a temporary snapshot containing only the bundled public notes (since
ADR 0026, a fictional Los Angeles trip plan; see `data/README.md`),
with read-only file permissions. Child environments exclude provider keys, proxy
variables, debug settings, and Open-Meteo endpoint overrides. Open-Meteo caching is
disabled for the child process. Tavily uses a bearer header, never a key in its URL;
its client rejects redirects and ambient proxies. Remote content is untrusted
reference data.

Local MCP subprocesses are ordinary host processes, not an operating-system sandbox.
The Open-Meteo package itself performs outbound HTTP requests. Application-level
schema, result, timeout, and size checks limit the exposed capability but do not
prove wire-level confinement. M5 owns broader failure, privacy, and security
acceptance. A location may reveal personal information; tests use fixed public
cities, and metadata logs omit queries, coordinates, arguments, and results.

## Why Open-Meteo is the third server

Weather adds a useful structured capability that differs from static file reading
and broad web search. A question such as "What is the forecast for Seattle?" can
demonstrate dependent reasoning: geocode a place, pass the returned coordinates to
the forecast tool, then explain the result. The live data also makes genuine tool
use observable without relying on a memorized static answer.

The integration uses the community
[`cmer81/open-meteo-mcp`](https://github.com/cmer81/open-meteo-mcp) implementation,
distributed through npm as `open-meteo-mcp-server`, pinned to version 2.5.0. The
package declares the MIT license. Weather and geocoding data come from
[Open-Meteo](https://open-meteo.com/). Open-Meteo describes its free API as
keyless for non-commercial use and requires attribution; current terms and limits
must be rechecked before deployment or any different use. This project neither
claims authorship of the external server nor redistributes its source as original
assignment code.

## Memory and observable evidence

One native LangGraph `InMemorySaver` retains successful turns by `session_id`,
pruned to each session's latest checkpoint after every turn; a session idle longer
than `A1_SESSION_IDLE_SECONDS` is forgotten (ADR 0023).
Successful history includes the human message, assistant tool calls, tool results,
and final answer. The entire turn is committed after a valid final answer; failed
partial transcripts do not become successful history. Failed pending queries can
remain in native in-memory checkpoints. Session IDs are routing labels rather than
authenticated identities; keep local binding on loopback.

Ignored private runtime logs retain generated request/session tags, model and tool
counts, allowed tool names, server names, statuses, durations, result lengths, and
available aggregate token usage. They omit prompts, answers, arguments, result
content, credentials, exact locations, and hidden reasoning. Usage is unknown when
a provider attempt does not return accounting; an error is not proof of zero cost.
Only reviewed sanitized English reports enter the versioned planning ledger.

## Repeatable acceptance

Use a new output filename for every run; existing evidence cannot be replaced. Each
explicit probe supervises its own child processes and verifies cleanup.

```sh
uv run --frozen python scripts/workflow.py run --label m3-open-meteo-offline -- \
  uv run --frozen python -m scripts.verify_m3 --offline \
  --output planning/evidence/m3-open-meteo-offline-newrun-20260930.json
```

Offline mode starts the real installed Filesystem and Open-Meteo MCP subprocesses,
uses `tools/list`, performs an allowed Filesystem read, validates exposed/discovered
schemas, rejects traversal and invalid weather arguments before any network call,
and checks subprocess cleanup. It does not call the Open-Meteo API.

```sh
uv run --frozen python scripts/workflow.py run --label m3-open-meteo-online -- \
  uv run --frozen python -m scripts.verify_m3 --online \
  --output planning/evidence/m3-open-meteo-online-newrun-20260930.json
uv run --frozen python scripts/workflow.py run --label m3-open-meteo-http -- \
  uv run --frozen python -m scripts.verify_m3 --http \
  --output planning/evidence/m3-open-meteo-http-newrun-20260930.json
```

Online protocol mode adds exactly one bounded public-city geocoding call, one
dependent forecast call, and one Tavily search, with no model request. HTTP mode
starts the production launcher and sends at most three chats: one Filesystem task,
one weather task that requires geocoding before forecast, and one Tavily task. Each
chat permits at most four model calls and three tool attempts. The exact Tavily
smoke case expects one search; this is a probe acceptance criterion, not the
production count policy. Under ADR 0015 repeated searches share the general
budgets. Probes do not retry external calls. They correlate runtime tool names
with requests rather than accepting unsupported model claims.

Replacement acceptance passed in the
[offline](evidence/m3-open-meteo-offline-20260930.json),
[online](evidence/m3-open-meteo-online-20260930.json),
[HTTP](evidence/m3-open-meteo-http-20260930.json), and
[standalone](evidence/m3-open-meteo-standalone-20260930.json) reports. They record
cleanup, source/dependency identity, bounded usage, 17 discovered weather tools,
the two-tool public allowlist, two real Open-Meteo calls, one direct Tavily call,
and the three expected production HTTP tool paths. The 2026-09-29 superseded
third-server reports remain historical evidence only and cannot verify this design.

Run the ordinary quality checks from this directory:

```sh
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
uv lock --check
python3 scripts/workflow.py check
```

CI repeats tests and real offline MCP discovery in both the checkout and an isolated
assignment-only copy. It does not receive provider keys and makes no live weather
request. Final submission still needs M4, M5, M5C, M6, and M7, including the owner's
process narrative and reflection.
