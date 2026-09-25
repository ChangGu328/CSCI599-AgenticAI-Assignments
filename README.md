# CSCI599 Agentic AI Assignments

Private semester repository for four individual assignments.

| Assignment | Directory | Current state |
| --- | --- | --- |
| Assignment 1 | [assignment1](assignment1/README.md) | M2 native HTTP and memory verified; MCP integration next, then containerization and GCP deployment |
| Assignment 2 | [assignment2](assignment2/README.md) | Requirements not received |
| Assignment 3 | [assignment3](assignment3/README.md) | Requirements not received |
| Assignment 4 | [assignment4](assignment4/README.md) | Requirements not received |

All repository content and submitted deliverables must be in English. Conversation with the owner may be in Chinese.

Each assignment owns its instructions, dependencies, tooling, documentation, and evidence. Assignment 1 must work after copying its directory alone to a clean location. Root files and GitHub workflows are conveniences, never submission dependencies.

Start with `assignment1/AGENTS.md`, then `assignment1/planning/README.md`. Run from `assignment1`:

```sh
python3 scripts/workflow.py check
uv sync --locked --dev
uv run --frozen pytest -q
python3 scripts/workflow.py status
```

See the assignment-local M2 guide for native HTTP launch and verification, and the
M1 guide for pinned Node setup and protocol probes. Production MCP integration and
cloud deployment remain pending; the grading submission is not ready.

The GitHub remote is https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments.
