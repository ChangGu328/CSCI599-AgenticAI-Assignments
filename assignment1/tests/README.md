# Test scope

The offline suite covers foundation tooling, M1 probe controls, and the M2 local
HTTP service. From the assignment directory, install locked development
dependencies with `uv sync --locked --dev`, then run:

```sh
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
```

Strict typing covers `app/`, `main.py`, and the M1/M2 verification utilities. The
older workflow and all test modules are not claimed as fully typed.

| Tests | Offline scope |
| --- | --- |
| [test_workflow.py](test_workflow.py), [test_ignore_policy.py](test_ignore_policy.py) | Record integrity, safe evidence, assignment independence, and sensitive/generated path exclusions |
| [test_compatibility.py](test_compatibility.py), [test_preflight.py](test_preflight.py) | M1 probe validation, isolation, bounds, cleanup, and sanitized failures |
| [test_agent.py](test_agent.py) | Genuine native checkpointer state with deterministic model doubles; history, isolation, serialization, cancellation, capacity, output bounds, and tracing suppression |
| [test_api.py](test_api.py) | Actual ASGI application with an injected offline model; request validation, safe errors, admission, lifespan, memory routing, and metadata privacy |
| [test_settings_provider.py](test_settings_provider.py) | Settings validation, explicit provider configuration, mocked error categories, incomplete response rejection, and log permissions/rotation |
| [test_verify_m2.py](test_verify_m2.py) | Explicit online opt-in, immutable report reservation, environment isolation, limits, metadata filtering, and synthetic process-tree cleanup |

These tests do not make paid provider calls. Simulated model/provider behavior is
not evidence of real model behavior or genuine MCP integration. The original
foundation-only tests also run with:

```sh
python3 -m unittest discover -s tests -p 'test_workflow.py' -v
python3 -m unittest discover -s tests -p 'test_ignore_policy.py' -v
```

Real Filesystem MCP compatibility is a separate explicit probe after the locked
Node setup and `npm ci --ignore-scripts`; see
[M1_COMPATIBILITY.md](../planning/M1_COMPATIBILITY.md). The M2 production HTTP probe
is also separate from ordinary pytest and CI:

```sh
uv run --frozen python -m scripts.verify_m2 --online --output planning/evidence/m2-http-new-run.json
```

Use a new output filename for every run. This command starts `main.py` on a chosen
localhost port, checks readiness and seven invalid requests, then makes at most
six real model requests without retries. It checks interleaved recall, fresh-session
isolation, and a general answer. A supervisor imposes a 420-second deadline and
cleans up owned processes. Evidence includes source/dependency hashes, versions,
pass/fail outcomes, and correlated runtime usage; it omits prompt/answer text,
raw session IDs, and secrets. The existing
[2026-09-25 report](../planning/evidence/m2-http-local-20260925.json) passed with six
requests and 744 input plus 126 output tokens.

No M2 result establishes MCP tool selection, container behavior, or a live cloud
service. The remaining stage-specific cases and release gates are tracked in
[TEST_PLAN.md](../planning/TEST_PLAN.md).
