# Assignment 2: Multi-Agent System with RAG and Orchestration

Status: M0 to M4 complete (see [planning/STATUS.md](planning/STATUS.md)):
dependencies locked, the RAG pipeline with chunk-level citations, the
multi-provider router, and the supervisor graph with three agents and the shared
Tavily MCP tool. The API and UI (M5) are in progress. Durable state (M6), the
container (M7), and the Cloud Run deployment (M8) are not built yet, and nothing
is deployed.

The goal is a LangGraph supervisor with three specialized agents, RAG over a real
corpus, Tavily Remote MCP for live knowledge, and routing across at least two LLM
providers. FastAPI will stream SSE to a vanilla HTML/JS page on Google Cloud Run.

## Start here

1. [AGENTS.md](AGENTS.md): working rules for this assignment.
2. [planning/IMPLEMENTATION_PLAN.md](planning/IMPLEMENTATION_PLAN.md): proposed
   architecture, open decisions, risks.
3. [planning/MILESTONES.md](planning/MILESTONES.md): milestones M0-M10 and their
   exit checks.
4. [planning/REQUIREMENTS.md](planning/REQUIREMENTS.md) and
   [planning/TEST_PLAN.md](planning/TEST_PLAN.md): every rubric clause mapped to
   checks.

## Checks available now

Foundation checks need only Python 3.13. Run them from this directory:

```sh
python3 scripts/workflow.py check
python3 -m unittest discover -s tests -p "test_*.py" -v
python3 scripts/workflow.py status
```

The locked application environment needs uv 0.12.18:

```sh
uv sync --locked --dev
uv run --frozen pytest -q
uv run --frozen python scripts/dependency_audit.py
uv run --frozen python scripts/compatibility.py --offline
```

The live probes (`--online`) need `assignment2/.env`; copy `.env.example` to
create it.

Setup, local run, deployment, provider requirements, and cost information will be
added as the milestones deliver them.
