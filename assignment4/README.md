# Assignment 4: Final Capstone

CSCI 599 Agentic AI, Fall 2026. The capstone is one original, production-ready
agentic application with at least three advanced features, a safety subsystem,
an evaluation subsystem and five deliverables.

## Stage

Planning (M0) is complete as of 2026-11-20, after a fix round that the
pre-merge review of its pull request called for; the risk spikes (M1) and the
test world with its gold labels and oracles (M2) come next. This directory holds
the planning package and the development ledger. No application code exists
yet, so this README has no setup, run or deployment instructions and no
Capability-to-Code Map; they are written with the application and are
requirements `SRC-*` in the register.

The owner accepted the application design on 2026-11-19 (decision record
0015). Due: 2026-12-10 23:59 PT (decision record 0019). The plan is in
`planning/IMPLEMENTATION_PLAN.md`; the decision records are in
`planning/decisions/`, with their index and the state of each in
`planning/README.md`.

The application: an accounts-payable exception desk. An agent investigates
supplier-invoice exceptions with a verified plan and cited contract clauses
and can never pay: a separate service that runs no model executes a payment
only after a controller's approval. Settling discrepancies with vendor agents
over A2A is a gated fifth feature. All data is synthetic.

## What is here

| Path | Content |
| --- | --- |
| `AGENTS.md` | Rules for anyone, human or agent, who changes this directory |
| `planning/` | Plan, requirement register, milestones, decisions, prompts, ledger, evidence |
| `scripts/workflow.py` | Development ledger: status, check, trace, record, milestone, run |
| `tests/` | Tests of the ledger and of this directory's records |
| `pyproject.toml` | Linter, formatter and type-checker settings |

## Checks

Run from this directory. Python 3.12 or later; no third-party package is needed.

```sh
python3 scripts/workflow.py status
python3 scripts/workflow.py check
python3 scripts/workflow.py trace
python3 -m unittest discover -s tests -p "test_*.py"
```

`check` verifies repository hygiene and the integrity of the ledger. `trace`
reports how the requirement register is covered by the checks of
`planning/TEST_PLAN.md` and fails on any gap. The linter, formatter and type checker
run through `uvx` at the versions the continuous-integration workflow pins
(ruff 0.17.6, mypy 2.4.1); the commands are in `AGENTS.md`.

The directory is self-contained: the four commands above work in a copy of it
outside the semester repository and outside Git.
