# Test scope

Tests cover foundation tooling and the safety/control behavior of M1 probes.
From the assignment directory, install locked development dependencies with
`uv sync --locked --dev`, then run `uv run --frozen pytest -q`.
The original foundation-only suite still runs with
`python3 -m unittest discover -s tests -p 'test_workflow.py' -v` and
`python3 -m unittest discover -s tests -p 'test_ignore_policy.py' -v`.
Real MCP compatibility is a separate explicit probe after `npm ci --ignore-scripts`.
Provider-backed tests are never silently run by ordinary unit tests or CI.
The future test matrix is in `planning/TEST_PLAN.md`.
Mocked tests must never be presented as evidence of real MCP integration.
