# Assignment 3: Personal Assistant on Hermes Agent

CSCI 599 Assignment 3. A personal assistant built on Hermes Agent (Nous Research),
planned to run as a Google Cloud Run instance, routing each request between a local
Gemma 4 model and a cloud model.

## Status

State at main `83f54cc` (2026-11-11). `planning/STATUS.md` and the event ledger
are the current record; this section is a summary.

What exists in the tree:

- `planning/`: requirements, test plan, implementation plan, decision records
  (ADRs 0001 to 0027 and 0030), prompt records, the event ledger and evidence.
- `src/a3_router/`: the routing proxy that chooses between the local and the
  cloud model for each user turn.
- `a3_assistant/`: the Hermes skills plugin (calendar, email, web search,
  weather, deadline tools).
- `skills/deadline-radar/`: the original skill, also published to a separate
  public repository
  (`planning/evidence/m3-skill-publication-20261111.json`).

What is and is not verified:

- The code is covered by offline tests against fakes (fake model backends and a
  fake SOCKS5 server for the router, fake HTTP transports for the skills). A
  few bounded live spikes are recorded in
  `planning/evidence/`; they are not a test of the assembled agent.
- The agent is not deployed. There is no public URL.
- No milestone is marked complete. Exit checks of M0 to M3 remain open; see
  [ADR 0022](planning/decisions/0022-m1-spike-gates-carried-forward.md),
  [ADR 0023](planning/decisions/0023-router-plan-rows-and-open-deviations.md)
  and `planning/evidence/m0-m3-progress-audit-20261111.json`.
- The README sections required for submission (routing rules, privacy policy,
  security, run instructions) are not written yet. The routing rules, the privacy
  policy sentence and the rate-limit switch commands are owed under ADR 0023
  (class C); the rest are owed at M10 (`planning/SUBMISSION_CHECKLIST.md`).

There are no run instructions for the agent itself yet. The offline checks below
all exited 0 at `83f54cc`, as recorded in
`planning/evidence/m0-m3-progress-audit-20261111.json` (that run added
`--offline` to `uv sync`, because the audit made no network call). Run them from
this directory:

```sh
uv sync --locked --dev
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
python3 -m unittest discover -s tests -p "test_*.py"
python3 scripts/workflow.py check --no-record
```

## Where to look

- [AGENTS.md](AGENTS.md): working rules for this assignment.
- [planning/README.md](planning/README.md): index of the planning package and the
  decision records.
- [planning/IMPLEMENTATION_PLAN.md](planning/IMPLEMENTATION_PLAN.md): the planned
  architecture, risks, and owner prerequisites. Statements there that have not
  been verified are marked as assumptions.

## Attribution

The platform is Hermes Agent (Nous Research) at git tag `v0.22.7`; tracked
evidence shows the short revision `b200f5bc60e3` and Python 3.14.7, while the
full 40-character commit, the tag object, a frozen install and the base image
digest are not yet in evidence, so the pin is partly verified (ADR 0022,
section 4) and the rest is owed at M7. The
fork-point attribution, license, and other external projects will be listed here
once the pin is confirmed (owed at M7).
