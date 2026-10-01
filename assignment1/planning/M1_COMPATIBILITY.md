# M1 Compatibility Baseline

M1 is complete against the compatibility-only gates approved in
[ADR 0008](decisions/0008-final-stage-cloud-deployment.md). See the
[completion evidence](evidence/m1-completion-local-first-20260925.json).
HTTP `/chat`, the production agent, and production MCP integrations remain native
local M2-M5 work. [ADR 0009](decisions/0009-container-after-local-development.md)
places containerization in M5C after full native acceptance. GCP project setup,
readiness, and deployment remain M6 work after container acceptance. Do not infer
rubric completion from probes or installed packages.

## Initial offline progress on 2026-09-25 UTC

- [Real local MCP and deterministic native memory](evidence/m1-offline-local-20260925.json): all five checks passed, with 14 tools discovered and the random fixture matched through raw MCP and the adapter.
- [Local configuration inventory](evidence/m1-preflight-inventory-20260925.json): no OpenAI key, Tavily key, or GCP project ID was configured at inspection time.
- [Keyless Tavily preflight](evidence/m1-preflight-tavily-20260925.json): failed usable-result validation after connecting and discovering the tool. [Two bounded diagnostic attempts](evidence/m1-tavily-diagnostic-20260925.json) established no usable source and did not establish a quota, billing, or authentication cause. No additional keyless retries were made.
- At this initial capture, OpenAI integration and project-specific GCP checks were unverified. No paid model call, build, or deployment had been executed.

Preserve the failed reports. A later credential-backed run or justified service
change must create new evidence; do not overwrite the failure or weaken source
validation to declare compatibility.

## Configured online follow-up on 2026-09-25 UTC

- [Credential-backed Tavily](evidence/m1-preflight-tavily-keyed-20260925.json) passed: five tools discovered, one schema-validated search, one usable public source. This supersedes the remote-access gap while preserving the earlier keyless failures.
- The owner selected `gpt-5.6-sol` locally. [The first integrated attempt](evidence/m1-preflight-openai-sol-20260925.json) completed one model request but failed before tool execution. Returned arguments were not retained, so its exact cause is not established.
- [The bounded recheck](evidence/m1-preflight-openai-sol-recheck-20260925.json) passed after explicit preservation of optional MCP schema fields: four real model calls, one real fixture read, same-thread recall, and native cross-thread isolation. All exact-path and original-schema checks remain enforced.
- Total reported OpenAI usage across both attempts: 1,126 input and 192 output tokens (1,318 total), with no SDK retries. See [the configured-provider report](evidence/m1-configured-provider-verification-20260925.json) for counts, source hashes and the pricing estimate. Token accounting is not an account invoice.
- At that capture, GCP project selection was missing and M1 remained in progress under the original plan. Project lifecycle, billing/education credits, APIs, permissions, and public access were unverified. No deployment or cloud configuration change occurred. The owner's later scheduling decision moves those pending gates to M6; it does not make them pass.

For this probe, explicit `strict=False` preserves the discovered MCP tool's optional
numeric `head` and `tail` fields. The tool boundary still accepts only the exact
fixture path argument and validates it against the original MCP schema. This is a
bounded compatibility choice, not the production schema policy. The reasoning
setting is explicitly `none` for the two documented supported model IDs; other
model settings are not silently rewritten. The successful check proves component
compatibility, not semantic tool selection or an implemented HTTP service.

## Selected environment

| Component | Locked selection |
| --- | --- |
| Python / Node / npm | 3.13.15 / 24.21.0 LTS / 11.19.0 |
| Python package manager | uv 0.12.18 |
| Graph / checkpoint | LangGraph 1.2.12 / native InMemorySaver |
| Framework / MCP adapter | LangChain 1.4.2 with `langchain.mcp.MCPAdapter` |
| MCP clients | FastMCP 4.0.9 and MCP Python SDK 2.2.0 |
| OpenAI integration | langchain-openai 1.6.6 and OpenAI SDK 3.19.2 |
| Local Filesystem MCP | @modelcontextprotocol/server-filesystem 2026.8.31 |
| M3 weather MCP | open-meteo-mcp-server 2.5.0; selected and locked during M3 |
| Optional Tavily stdio package | tavily-mcp 0.2.22 at M1; removed as unused by ADR 0021 cleanup, because runtime and probes use the hosted MCP |
| HTTP foundation | FastAPI 0.141.1 and Uvicorn 0.53.0 |
| Verified configured model | gpt-5.6-sol; integrated M1 probe passed |
| Original template candidate | gpt-5.4-mini-2026-03-17; account availability not tested |

All direct and transitive dependencies are captured in `uv.lock` and
`package-lock.json`. [The dependency report](evidence/m1-dependency-verification.json)
records versions, hashes, official sources, installation, and audit results. The
legacy `langchain-mcp-adapters` repository was archived on 2026-09-17. The maintained
adapter is beta; exact pins and real probes limit migration risk but do not remove
it. See [ADR 0007](decisions/0007-m1-compatibility-baseline.md).

## Independent setup

Run from the assignment directory. No semester root or Git checkout is needed.
Install uv 0.12.18 and use Node 24.21.0 from your version manager or the
[official distribution](https://nodejs.org/dist/v24.21.0/). Check the archive against
its official SHASUMS256.txt before using it. `.node-version` records the selection;
it does not install or switch Node by itself. The selected official Node release
includes npm 11.19.0. Git is needed only for the ignore-policy regression tests.

```sh
uv --version
node --version
npm --version
uv sync --locked --dev
npm ci --ignore-scripts
uv run --frozen python --version
uv pip check
```

`uv sync` creates a local `.venv` and can install the Python version in
`.python-version`. Optional isolated runtime/cache locations may be set through
`UV_PYTHON_INSTALL_DIR` and `UV_CACHE_DIR` under this assignment's ignored
`.artifacts/` directory. Add your selected Node `bin` directory to `PATH` for each
shell. On the initial macOS ARM64 workstation, the verified Node distribution is
kept in `.artifacts/runtime/node-v24.21.0-darwin-arm64/`; its `bin` subdirectory
can be added to `PATH`. Other platforms must install their own matching archive.
Do not commit installed runtimes, caches, `.venv`, or `node_modules`.
Installing packages requires registry access; running the local MCP probe does not.

## Ordinary checks

```sh
python3 scripts/workflow.py check
python3 scripts/workflow.py run --label regression-tests -- uv run --frozen pytest -q
python3 scripts/workflow.py run --label lint -- uv run --frozen ruff check .
python3 scripts/workflow.py run --label format -- uv run --frozen ruff format --check .
python3 scripts/workflow.py run --label m1-types -- uv run --frozen mypy
uv run --frozen pip-audit --local
npm audit --omit=dev
```

Mypy strict mode covers the new M1 probes and `app/`. The foundation workflow and
older unittest modules are not yet fully annotated. Vulnerability audits reflect
known advisories at execution time; they do not prove package code is safe.
Ordinary tests use offline cases and do not call OpenAI, Tavily, or the live
Open-Meteo API.

## Explicit compatibility experiments

Use a new output label for every run. Evidence files cannot be overwritten. The
workflow wrapper records source hashes, start/finish, duration, and exit status;
link each new report using `record --kind verification --evidence <relative-path>`.

```sh
python3 scripts/workflow.py run --label m1-offline -- uv run --frozen python -m scripts.compatibility --offline --output planning/evidence/m1-offline-local-001.json
uv run --frozen python -m scripts.preflight --inventory --output planning/evidence/m1-preflight-inventory-001.json
```

The offline probe starts the real locked Filesystem server through stdio, validates
the discovered schema, reads a random public fixture, and repeats the call through
MCPAdapter. It also tests native checkpoint retention and separate thread state.
The model is absent from this experiment; these checks establish protocol and
memory plumbing only. The upstream server advertises write tools, but this probe
selects only `read_text_file` on an ephemeral public fixture. Production read-only
confinement remains an M3/M5 requirement.

Create `.env` from `.env.example` only if it does not already exist; restrict its
permissions to the owner. Edit secrets locally and never paste them into chat,
commands, URLs, or reports. The preflight reads `.env` without variable
interpolation and uses only named settings. Existing explicit model configuration
is honored. It does not configure the future application runtime.

```sh
uv run --frozen python -m scripts.preflight --tavily --output planning/evidence/m1-preflight-tavily-001.json
uv run --frozen python -m scripts.preflight --openai --output planning/evidence/m1-preflight-openai-001.json
```

Tavily uses the official hosted Streamable HTTP endpoint. A configured key is sent
in an authorization header; when absent, the documented keyless header allows a
free, rate-limited exploration request. No key appears in a URL. This does not prove
production quota or availability. The probe discovers the real search tool,
validates its arguments, and requests one result for a fixed public query.

The OpenAI experiment requires `OPENAI_API_KEY`. It uses at most four model calls,
no SDK retries, a per-call output cap, and timeouts. It forces one discovered read
tool on a random public file, completes a model/tool round trip, then checks same-thread recall
and separate-thread isolation using a native graph checkpointer. The forced first
tool verifies compatibility; semantic tool selection remains M4. Reports retain
counts, hashes, tool names, selected model, usage, and pass/fail outcomes. They omit
raw model/tool content, credentials, exception messages, and hidden reasoning.
Isolated workers disable tracing and limit inherited configuration. Explicit
online modes may consume account quota; ordinary CI never receives provider keys.
A missing key or failed requested live probe returns a failure/unverified status.

## Cloud readiness deferred to M6

[The local preflight report](evidence/m1-cloud-local-preflight.json) records installed
Docker and gcloud tooling. Docker's daemon was unavailable; gcloud had a stored
active account but no selected project. Stored login presence does not prove a
valid remote token or deployment permission. No account configuration, API, billing,
IAM, or deployment state was changed.

The owner confirms no GCP project has been created. No project setting is required
for M1 or local M2-M5 work. At final-stage M6, create/select the intended project
within the deployment scope and configure `GCP_PROJECT_ID` in the ignored local
`.env`. Then check that explicit project's lifecycle, billing, linked course billing
account, education-credit balance/expiration, APIs, region, public-access constraints,
and deployer/runtime/build permissions. Retain reviewed booleans and conclusions,
not raw account data or credentials. Billing enabled does not establish available
education credit. A denied policy read remains unverified.

For the intended container path, check Cloud Run and Artifact Registry APIs, plus
Cloud Build if building remotely and Secret Manager for deployed keys. No API
should be enabled merely to complete this inspection. Final unauthenticated URL
access can only be tested after deployment in M6. Resolve local Docker availability
in M5C after native local completion; Docker is not needed for M2-M5. Do not use
Cloud Build before M6 as a workaround for
the deferred cloud stage. A remote release build can be chosen and verified in M6.
No tool or daemon is started merely because this plan describes it.

## Evidence and revised completion gate

[The M1 progress verification report](evidence/m1-progress-verification-20260925.json)
records tests, review fixes, content/secret checks, source hashes, and outstanding
gates. [The fresh-directory report](evidence/m1-standalone-verification-20260925.json)
records a separate dependency install, foundation checks, regressions, and genuine
offline MCP/native-memory execution without parent repository files.


The dependency report and local cloud report are immutable snapshots. New probe
reports use `m1-offline-*` and `m1-preflight-*` names; the event ledger records which
reports were reviewed. Consult generated [STATUS.md](STATUS.md) for stage state.
Real model/tool/native-memory integration, genuine local and remote MCP invocation,
locked dependencies, quality checks, and standalone reproduction have successful
evidence. The completion report maps those results to the revised M1 definitions
and records exact-source CI. Selected-project readiness remains pending in M6.
Previous reports that call it an M1 blocker accurately describe the earlier plan
and remain immutable. An implemented command with no successful execution is not
a passed gate. The production application and final cloud release remain unverified.

## Primary references

- [Maintained LangChain MCP integration](https://docs.langchain.com/oss/python/langchain/mcp)
- [LangGraph native persistence](https://docs.langchain.com/oss/python/langgraph/persistence)
- [Archived legacy adapter](https://github.com/langchain-ai/langchain-mcp-adapters)
- [Configured model capabilities and pricing](https://developers.openai.com/api/docs/models/gpt-5.6-sol)
- [Original model candidate](https://developers.openai.com/api/docs/models/gpt-5.4-mini)
- [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)
- [Tavily remote MCP](https://docs.tavily.com/documentation/mcp)
- [Tavily keyless access](https://docs.tavily.com/documentation/keyless)
- [Cloud Run setup](https://docs.cloud.google.com/run/docs/setup)
- [Cloud Run public access](https://docs.cloud.google.com/run/docs/authenticating/public)
- [Google Cloud education grants](https://docs.cloud.google.com/billing/docs/how-to/edu-grants)
