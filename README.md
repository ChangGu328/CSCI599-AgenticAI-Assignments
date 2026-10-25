# CSCI599 Agentic AI Assignments

Private semester repository for four individual assignments.

| Assignment | Directory | Current state |
| --- | --- | --- |
| Assignment 1 | [assignment1](assignment1/README.md) | Completed and submitted |
| Assignment 2 | [assignment2](assignment2/README.md) | In progress: M0 complete, M1 next; due 2026-10-27 |
| Assignment 3 | [assignment3](assignment3/README.md) | Requirements not received |
| Assignment 4 | [assignment4](assignment4/README.md) | Requirements not received |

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

The GitHub remote is https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments.
