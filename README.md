# CSCI599 Agentic AI Assignments

Private semester repository for four individual assignments.

| Assignment | Directory | Current state |
| --- | --- | --- |
| Assignment 1 | [assignment1](assignment1/README.md) | Completed and submitted |
| Assignment 2 | [assignment2](assignment2/README.md) | Completed and submitted |
| Assignment 3 | [assignment3](assignment3/README.md) | In progress: planning (M0); due 2026-11-17 |
| Assignment 4 | [assignment4](assignment4/README.md) | In progress: planning (M0) |

All repository content and submitted deliverables must be in English. Conversation with the owner may be in Chinese.

Each assignment owns its instructions, dependencies, tooling, documentation, and evidence. Each assignment must work after copying its directory alone to a clean location. Root files and GitHub workflows are conveniences, never submission dependencies.

## Assignment 1

Start with `assignment1/AGENTS.md`, then `assignment1/planning/README.md`. Run from `assignment1`:

```sh
python3 scripts/workflow.py check
uv sync --locked --dev
uv run --frozen pytest -q
python3 scripts/workflow.py status
```

See the assignment-local M3 guide for native HTTP launch and integration checks,
and the M1 guide for pinned Node setup.

## Assignment 2

Start with `assignment2/AGENTS.md`, then `assignment2/planning/IMPLEMENTATION_PLAN.md`. Run from `assignment2`:

```sh
python3 scripts/workflow.py check
python3 -m unittest discover -s tests -p "test_*.py" -v
python3 scripts/workflow.py status
```

## Assignment 3

Start with `assignment3/AGENTS.md`, then `assignment3/planning/README.md`. Run from `assignment3`:

```sh
python3 scripts/workflow.py status
python3 scripts/workflow.py check --no-record
uv sync --locked --dev
uv run --frozen pytest -q
```

The `Assignment 3 offline verification` workflow runs the offline checks on every
change under `assignment3/`. It has no credentials; live checks run locally.

## Assignment 4

Start with `assignment4/AGENTS.md`, then `assignment4/planning/README.md`. Run from `assignment4`:

```sh
python3 scripts/workflow.py status
python3 scripts/workflow.py check
python3 scripts/workflow.py trace
python3 -m unittest discover -s tests -p "test_*.py"
```

The `Assignment 4 offline verification` workflow runs the offline checks on every
pull request that changes `assignment4/`. It has no credentials; live checks run locally.

The GitHub remote is https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments.
