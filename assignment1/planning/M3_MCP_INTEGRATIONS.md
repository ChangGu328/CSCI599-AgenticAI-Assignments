# M3: Three Real MCP Integrations

The native application now discovers and calls Filesystem MCP, Tavily hosted MCP,
and an original Course Resources SQLite MCP server. The three targeted HTTP smoke
requests passed with actual model-selected tools. This is M3 integration evidence;
broad behavior evaluation remains M4 and complete safety acceptance remains M5.
No container or GCP project is required. Run commands from this assignment directory.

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

For a new setup only, copy `.env.example` to `.env`, privately configure both
`OPENAI_API_KEY` and `TAVILY_API_KEY`, and run `chmod 600 .env`. Preserve an existing
file; never put keys in command arguments, URLs, reports, or Git. Named environment
values override local `.env` values without interpolation. No GCP values are used.

```sh
uv run --frozen python main.py
```

The default address is `http://127.0.0.1:8080`. Stop with Ctrl-C. Startup verifies
bundled data, builds or validates the SQLite database, creates a temporary note
snapshot, starts both local MCP processes, and discovers all three servers.
Shutdown closes MCP sessions, subprocesses, provider clients, and logging resources.

```sh
curl -sS http://127.0.0.1:8080/health
curl -sS http://127.0.0.1:8080/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"Read session-memory.md and summarize its checkpoint advice.","session_id":"m3-demo"}'
```

`POST /chat` retains the M2 contract: exactly `query` and `session_id` in the
request, and `{"response":"..."}` on success. The instance/request correlation
headers and controlled error format are unchanged. `/health` does not call the
model or search; successful startup discovery is not proof of later availability.
See [the M2 contract and limits](M2_LOCAL_SERVICE.md) for shared HTTP behavior.

## Modes and budgets

| Setting | Default | Behavior |
| --- | --- | --- |
| `A1_MCP_MODE` | `all` | All three servers; Tavily key required |
| `A1_MCP_MODE=local` | Explicit override | Filesystem and Course Resources only |
| `A1_MCP_MODE=off` | Explicit override | Historical M2 no-tool mode; no Node/Tavily requirement |
| `A1_MAX_TOOL_CALLS` | 3 | 1-6 total calls per turn |
| `A1_MAX_MODEL_CALLS` | 4 | 2-7; at least tool limit plus one |
| Tavily calls | At most 1 per turn | Basic search; 1-3 results |
| Tool execution | 20 seconds | Also bounded by whole-turn deadline |
| `A1_REQUEST_TIMEOUT_SECONDS` | 60 | Covers session wait and model/tool loop, accepted up to 90 |
| `A1_MAX_OUTPUT_TOKENS` | 512 | Per model request; no SDK retries |

`local` and `off` are development modes and do not establish three-server
acceptance. Ordinary tests use injected model doubles and real local MCP cases;
they do not make paid calls. Model/tool limits constrain each turn, not total
account spending. Client retries can incur new charges.

## Tools and data boundaries

| Exposed name | Inputs | Source and restrictions |
| --- | --- | --- |
| `filesystem_read_text_file` | `path` | Exact enum of bundled note basenames; no arbitrary path, writes, or directory operations |
| `resources_search_resources` | `query`, optional `limit` | Query 1-200 characters, limit 1-10; parameterized read-only SQLite search |
| `resources_get_resource` | `resource_id` | Validated bounded ID; returns one record or null |
| `tavily_search` | `query`, optional `max_results` | Query 1-400 characters, results 1-3; fixed hosted HTTPS endpoint |

MCPAdapter imports real discovered tools. Arguments must pass both the restrictive
public tool schema and the discovered upstream schema after authorized translation.
The model sees only four allowed tools even though upstream discovery advertises
14 Filesystem and five Tavily tools. Production uses automatic tool choice and
never keyword routing. `strict=False` preserves optional fields; it does not skip
local validation. Tool errors become controlled error messages for the model.
Invalid names/IDs, budget exhaustion, and invalid final answers fail the turn.

The original additional server adds structured metadata lookup: IDs, topics,
source URLs, and note paths. This supports future dependent catalog-to-file tasks
without exposing SQL. `data/resources.json` and six original English notes are
tracked. The generated database is ignored at `.artifacts/catalog/resources.sqlite`.
It is verified against source hashes, schema, and rows before reuse; a stale or
unknown database is rejected without overwriting it. After an intentional fixture
edit, inspect and preserve the old generated database before rebuilding with
`uv run --frozen python -m scripts.build_catalog`.

Filesystem receives a temporary snapshot containing only bundled public notes,
with read-only file permissions. Child environments exclude provider keys and
ambient proxy/debug settings. Tavily uses a bearer header, never a key in its URL;
its client rejects redirects and ambient proxies. Results are bounded and checked
before returning to the model. Remote content is untrusted reference data.
These local subprocesses are ordinary host processes, not an operating-system
sandbox. SDKs receive responses before application-level output checks; M5 owns
broader failure and security acceptance. Secret-pattern checks are defense in depth,
not a complete detector for all private information.

## Memory and observable evidence

One native LangGraph `InMemorySaver` retains successful turns by `session_id`.
Successful history includes the human message, assistant tool calls, tool results,
and final answer. The entire turn is committed after a valid final answer; failed
partial tool transcripts do not become successful history. Failed pending queries
can remain in native in-memory checkpoints. Session IDs are routing labels rather
than authenticated identities; keep local binding on loopback.

Ignored private runtime logs retain request/session tags, model and tool counts,
allowed tool names, server names, statuses, durations, result lengths, and available
aggregate token usage. They omit prompts, answers, arguments, result content,
credentials, and hidden reasoning. Usage is unknown when a provider attempt did
not return accounting; an error is not proof of zero cost. Only reviewed sanitized
English reports enter the versioned planning ledger.

## Repeatable acceptance

Use a new output filename for every run; existing evidence cannot be replaced.
Each explicit probe supervises its own child processes and verifies cleanup.

```sh
uv run --frozen python scripts/workflow.py run --label m3-local-protocol -- \
  uv run --frozen python -m scripts.verify_m3 --offline \
  --output planning/evidence/m3-offline-new-run.json
```

The offline mode discovers and invokes both local production servers, checks
fixture/result agreement, rejects traversal, unavailable write tools, extra SQL
arguments and invalid limits, and checks subprocess cleanup. It needs no keys.

```sh
uv run --frozen python scripts/workflow.py run --label m3-remote-protocol -- \
  uv run --frozen python -m scripts.verify_m3 --online \
  --output planning/evidence/m3-online-new-run.json
uv run --frozen python scripts/workflow.py run --label m3-tool-http -- \
  uv run --frozen python -m scripts.verify_m3 --http \
  --output planning/evidence/m3-http-new-run.json
```

Online mode adds at most one direct Tavily search and no model request. HTTP mode
starts the actual production launcher and sends at most three chats; each permits
at most four model calls and three tool calls, including at most one search.
The probe never retries a paid call. It correlates actual runtime tool names with
the three HTTP requests rather than accepting unsupported model claims.

Recorded M3 evidence:

- [Local protocol](evidence/m3-offline-20260929.json): both local servers, actual reads/queries, schema rejection checks, and cleanup passed.
- [Remote protocol](evidence/m3-online-20260929.json): all three discovered, one Tavily search returned three validated results, cleanup passed.
- [Production HTTP](evidence/m3-http-20260929.json): three successful chats, one call each to Filesystem, catalog, and Tavily; six model calls with 4,566 input and 172 output tokens; cleanup passed.

These runs used two total Tavily searches: one direct and one through HTTP. Counts
are observed test usage, not an account billing statement. No exact dollar amount
is asserted. The maintained LangChain adapter is beta and remains pinned; the
hosted Tavily server can change independently, so schema hashes are recorded.

Run the ordinary quality checks from this directory:

```sh
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
uv lock --check
python3 scripts/workflow.py check
```

CI repeats tests and real offline MCP probes in both the checkout and an isolated
assignment-only copy. No provider keys enter CI. Final submission still needs M4,
M5, M5C, M6, and M7, including the owner's process narrative and reflection.
