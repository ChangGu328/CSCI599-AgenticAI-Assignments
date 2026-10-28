# Assignment 2: Multi-Agent System with RAG and Orchestration

Status: M0 to M6 complete (see [planning/STATUS.md](planning/STATUS.md)):
dependencies locked, the RAG pipeline with chunk-level citations, the
multi-provider router, the supervisor graph with three agents and the shared
Tavily MCP tool, the FastAPI SSE API with the vanilla chat page, which runs
locally, and durable state with resilience (M6). M6 has one disclosed failed
check: the local held-out suite A passed 9 of 12 cases. The owner chose to
record it unchanged and fix it in a follow-up before M8, whose sealed suite B is
the final acceptance (planning/evidence/m6-completion-addendum-20261028.json).
All grader tasks and live fault cases pass. The container (M7) and the Cloud Run
deployment (M8) are not built yet, and nothing is deployed.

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

## Run the app locally

The chat page and API need the generated corpus index (`chroma_index/` and
`data/generated/`, not in Git) and provider keys in `assignment2/.env` for full
answers. Without them the app still starts, `/health` names what is missing, and
answers degrade with a notice. To build the index from the pinned PEP corpus (the
full sequence and its checks are in
[docs/sections/rag-pipeline.md](docs/sections/rag-pipeline.md), Section
"Commands"):

```sh
uv run --frozen python -m src.rag.ingest estimate   # token and cost estimate (free)
uv run --frozen python -m src.rag.ingest build      # embeddings: paid (OpenAI, about USD 0.07), refuses above USD 1
uv run --frozen python -m src.rag.verify_index      # check the index (free)
```

Then, from this directory:

```sh
uv sync --locked --dev
uv run --frozen uvicorn main:app --host 127.0.0.1 --port 8080
```

Then open <http://127.0.0.1:8080/>. `POST /api/chat` streams the answer as
Server-Sent Events; `GET /health` reports each dependency. The page, the frame
contract, and the health fields are described in
[docs/sections/api-and-frontend.md](docs/sections/api-and-frontend.md).
Conversation memory is in-process in this build (not durable; M6 adds Firestore).

To try the page without credentials, a labeled test-double server runs the same
app over scripted models and a fake Tavily server (not real answers):

```sh
uv run --frozen python tests/app/serve_ui_doubles.py --port 8765
```

Deployment, provider requirements, and cost information will be added as the
milestones deliver them.
