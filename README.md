# CSCI599 Agentic AI Assignments

Private semester repository for four individual assignments.

| Assignment | Directory | Current state |
| --- | --- | --- |
| Assignment 1 | [assignment1](assignment1/README.md) | Foundation scaffold; agent implementation pending |
| Assignment 2 | [assignment2](assignment2/README.md) | Requirements not received |
| Assignment 3 | [assignment3](assignment3/README.md) | Requirements not received |
| Assignment 4 | [assignment4](assignment4/README.md) | Requirements not received |

All repository content and submitted deliverables must be in English. Conversation with the owner may be in Chinese.

Each assignment owns its instructions, dependencies, tooling, documentation, and evidence. Assignment 1 must work after copying its directory alone to a clean location. Root files and GitHub workflows are conveniences, never submission dependencies.

Start with `assignment1/AGENTS.md`, then `assignment1/planning/README.md`. Run from `assignment1`:

```sh
python3 scripts/workflow.py check
python3 scripts/workflow.py run --label scaffold-tests -- python3 -m unittest discover -s tests -v
python3 scripts/workflow.py status
```

The scaffold does not call an LLM, start an MCP integration, or deploy a cloud service. The grading submission is not ready.

The GitHub remote is https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments.
