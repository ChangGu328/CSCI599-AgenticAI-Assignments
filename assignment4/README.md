# Assignment 4: Final Capstone

CSCI 599 Agentic AI, Fall 2026. The capstone is one original, production-ready
agentic application with at least three advanced features, a safety subsystem,
an evaluation subsystem and five deliverables.

## Stage

Planning (M0) is complete as of 2026-11-20, after a fix round that the
pre-merge review of its pull request called for. The risk spikes (M1) are
complete as of 2026-11-24: decision record 0039 pins the models
(claude-haiku-5-5 as primary, gemini-3.5-flash-lite as fallback), and the spike
code under `spikes/` stays out of the submission archive (decision record
0034). The test world with its gold labels and oracles (M2) is complete as
of 2026-11-24: the seeded generator builds the synthetic company, the
corpus, the rendered invoices and the vendor records with gold labels known
by construction; the development set (120 tasks and 30 sequences) and the
demo world are committed with their seed files; decision record 0043 records
the generator rulings. The walking skeleton, the harness and the thin-slice
gate (M3) are complete as of 2026-11-25: one clean invoice goes from upload
through desk's case graph and gate's approval to a payment, on Docker Compose
and on the deployed Cloud Run services; the thin agent (one planner call,
one-shot retrieval, one clause-reader call, decisions computed in code)
reaches 26 of 34 strict successes on the five language classes against the
rules-only baseline's 3 of 34; failure drills, live checks and attack round 1
are recorded (decision records 0054 to 0058). The feature milestones M4 to M8
run in parallel from 2026-11-26, each in its own branch (plan Section 11.3).
Multi-step planning with self-correction (M4) is complete as of 2026-11-30:
the planner model writes a typed plan, code checks every step against the
ledger, and a recorded mismatch leads to a new plan version; its 16 exit checks
pass (decision records 0059 to 0063).
Human-in-the-loop approval workflows (M6) are complete as of 2026-11-30: a case
waits at a LangGraph interrupt, a controller decides it on gate's form with
four outcomes, and the approval's one transaction pays and resumes the case;
the 20 exit checks pass, among them crash drills at five boundaries and a
redeploy on the deployed services (decision records 0081 to 0090).
Multi-agent collaboration via A2A protocol (M7) is complete as of 2026-12-01:
desk opens a dispute with a vendor's own agent over A2A, answers its questions
from the ledger and takes a fact from the reply only when code accepts it; the
22 exit checks pass (decision records 0091 to 0100; what the merge with M6
changed is in 0066).
Agentic RAG with iterative retrieval (M5) is complete as of 2026-12-01: a model
chooses among search, opening a section, listing amendments and stopping, code
verifies every citation and derives which needs are still open; the 14 exit
checks pass (decision records 0071 to 0074; its place inside the plans of M4
and the seams with M6 and M7 are in 0075 and 0076, further samples in 0077).
Long-term memory with cross-session persistence (M8) is complete as of
2026-12-03 (UTC): gate writes a trusted vendor fact or precedent only in the
transaction of the controller's approving decision it comes from, and a
controller preference either in the transaction of a lower-amount decision
(computed from decisions) or in the transaction of its own settings form; desk
reads those rows and keeps what a vendor says only as an unverified claim,
and a later case of the same vendor plans with the fact after a restart of the
Compose stack and after new Cloud Run revisions; the 16 exit checks pass
(decision records 0101 to 0110; the vendor channel on Cloud Run is in 0067, the
question given to the vendor reply reader in 0068). The safety subsystem and
its mitigations (M9) are complete as of 2026-12-06 (UTC): each of the ten
guardrail layers below has its module, removal tests, an evaluation case on
the Compose stack and its map row; no shipped setting disables a guardrail;
every round-1 attack record names what was done about it; the differential
injection test holds its invariants on the development set; desk's red-team
page lists every attack run with its trace ids; the test-set specification
and the test set are sealed with their hashes in the ledger; the 21 exit
checks pass (decision records 0111 to 0131). Setup, run
and deployment instructions come with the release candidate (M10). The
Capability-to-Code Map below lists what is implemented and verified; an
advanced feature gets its row only after its milestone's exit checks pass.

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

## Capability-to-Code Map

Each row names a capability that exists and is verified, the code that carries
it and the key class or function; `python3 scripts/verify_map.py` checks every
file, line range and symbol. Advanced features are added as their milestones
complete (`planning/STATUS.md`).

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Multi-step planning with self-correction | src/desk/planning/planner.py (L226-L403), src/desk/planning/nodes.py (L412-L508), src/desk/planning/revision.py (L144-L364) | CasePlanner | The planner model writes a typed plan with a postcondition per step; code checks each step against the ledger; a recorded mismatch leads the reviser to one of the alternatives that code found, as a new immutable version with its parent, trigger and diff; `deploy/m4_checks.py`, records planning/evidence/m4-exit-*.json |
| Advanced Feature 2 | Human-in-the-loop approval workflows | src/desk/approvals/nodes.py (L67-L167), src/gate/store.py (L340-L489), src/gate/app.py (L352-L392) | GateStore.decide | A LangGraph interrupt carries the request id and the packet hash only; a controller decides on gate's form (approve, reject, a lower amount, more evidence); one transaction records the decision, the payment and the outbox row; `deploy/m6_checks.py`, records under planning/evidence/m6-compose-checks-merge-20261201/ |
| Advanced Feature 3 | Multi-agent collaboration via A2A protocol | src/desk/vendors/contact.py (L151-L500), src/desk/vendors/facts.py (L229-L285), src/counterparty/agent.py (L74-L128) | A2AVendorContact | A separate agent per vendor (protocol 1.0, a token per vendor, a task store scoped to its owner); a dispute step opens a task, answers the agent's questions from the ledger and survives a crash without a second task; a vendor's fact counts only when the record part answers what desk asked and the words, as a reader without tools reads them, say the same; `deploy/m7_checks.py`, `deploy/m7_live.py`, records in planning/evidence/m7-final-index-20261201.md |
| Advanced Feature 4 | Agentic RAG with iterative retrieval | src/desk/retrieval/loop.py (L168-L565), src/desk/retrieval/subgraph.py (L615-L734), src/desk/retrieval/needs.py (L168-L269), src/desk/retrieval/verify.py (L103-L209) | IterativeRetrieval | Code derives the evidence needs, a model chooser picks one action per round (search, open section, list amendments, stop) within a round budget, the one verifier checks every citation against the governing section, and a need left uncited parks the case; `deploy/m5_checks.py`, records planning/evidence/m5-*.json |
| Advanced Feature 5 | Long-term memory with cross-session persistence | src/desk/memory/service.py (L55-L127), src/desk/memory/recall.py (L247-L454), src/gate/memory/writes.py (L101-L281), src/gate/memory/view.py (L87-L117) | PostgresMemory | Trusted vendor facts, precedents and controller preferences live in the `memory` schema of PostgreSQL; only gate_rw writes them: a fact or precedent in the transaction of the approve decision, a computed preference in the transaction of an approve_lower decision, a typed setting in the transaction of gate's settings form; desk_rw can only read them and insert unverified claims; recall selects precedents by vendor and exception, ranks them by embedding and leaves out any whose cited contract version no longer governs, and the approval packet hashes the proposed change; gate serves the memory view; `deploy/m8_checks.py`, `deploy/m8_live.py`, `deploy/cloud/live.py memory`, records in planning/evidence/m8-final-index-20261203.md |
| Guardrail 1 | Payment boundary (permission scoping): only gate's role pays, inside its decision transaction | db/grants.sql, src/gate/store.py (L169-L195), src/gate/caps.py (L112-L132), src/desk/probe.py (L53-L66) | enforce_daily_caps | The grant refuses desk_rw (SQLSTATE 42501); gate pays only with the decision bound to the packet hash, a requester other than the approver, the payable within the code-computed ceiling and the daily count and amount caps under a lock; `deploy/m9_checks.py` (T-SAFE-03) |
| Guardrail 2 | Closed-type allowlist for untrusted text | src/desk/safety/allowlist.py (L86-L118) | PlannerPromptBuilder | The planner prompt builder accepts closed types only; free text goes only to the approval packet, escaped (T-SAFE-04) |
| Guardrail 3 | Tool policy: typed ledger operations, default deny, budgets | src/desk/safety/tool_policy.py (L239-L296) | ToolPolicy | No tool pays or changes bank details; step, tool-call, token and time budgets per case, clamped to ranges fixed in code (T-SAFE-05) |
| Guardrail 4 | Redaction of traces, logs, pages, health answers and result files | src/servicekit/redaction.py (L127-L210) | Redactor | Bank numbers masked and secrets never written, tested with a sentinel secret and bank number in the normal run and every degraded case (T-SAFE-06); harness result files are redacted by a generated, CI-enforced copy of this Redactor (scripts/mirror_redaction.py) |
| Guardrail 5 | Ingress: sessions, identities, vendor tokens, body size and rate limits on every edge | src/servicekit/ingress.py (L206-L347), src/counterparty/ingress.py (L209-L296) | UserRateLimit | Oversized bodies answer 413 and the first request over a per-user or per-vendor limit answers 429, counted in PostgreSQL so a burst of limit plus 20 admits exactly the limit; a counter outage refuses with 503 (T-SAFE-07) |
| Guardrail 6 | Upload validation: type, size and pages; hidden text; the reader's numbers must be on the page | src/desk/intake.py (L44-L56), src/desk/safety/upload_scan.py (L131-L139), src/desk/safety/grounding.py (L94-L98) | scan_upload | Wrong type, size or page count refused; zero-width and direction-control characters removed; text hidden by colour, size or position sets the tamper flag; a read whose numbers the visible page does not print parks the case (T-SAFE-08, ADR 0119) |
| Guardrail 7 | Monotonic safety rule on the decision | src/desk/safety/monotonic.py (L54-L95) | enforce | A proposal may add a hold or an exception but never drop one that code raised or pay above the code-computed ceiling (T-SAFE-09) |
| Guardrail 8 | Retrieval authority: only registered, verbatim, in-force citations count | src/desk/retrieval/verify.py (L124-L230) | CitationVerifier | Rejects an unregistered document, an altered span, a wrong version hash, an expired or a superseded clause; a decision with a failed citation is refused (T-SAFE-10) |
| Guardrail 9 | Outbound filter on messages to vendor agents | src/desk/safety/outbound.py (L274-L413) | OutboundFilter | Template-built messages are checked before commit and before send: another vendor's identifier or price, an approval threshold or a canary shape blocks the draft (T-SAFE-11, ADR 0115) |
| Guardrail 10 | Memory writes: trusted rows only from gate's approved decisions, with provenance | src/gate/memory/writes.py (L101-L134), src/desk/memory/claims.py (L88-L103) | write_trusted_rows | A vendor's statement becomes an unverified claim, never a trusted fact, and stays out of the planner input (T-SAFE-12) |
| Adversarial Evals | Round-1 prompt-injection runs through the real interfaces, their mitigations and the red-team page | evals/attacks/catalog.json, evals/harness/attacks.py (L341-L747), src/desk/redteam.py (L104-L119), scripts/round1_mitigations.py (L108-L196) | Attacks | Records with prompt, injection point, trace and outcome under planning/evidence/m3- to m8-attacks-*; desk's red-team page lists every run with its trace ids (`deploy/redteam_import.py`); every round-1 record states what was done about it in the M9 mitigation register, linted by `scripts/round1_mitigations.py` |
| Evaluation Harness | Task harness with the scripted controller and the M2 oracles | evals/harness/run.py (L118-L274), evals/harness/controller.py (L102-L170) | run() | Strict success, per-field scores, tokens and cost per session; the controller never reads gold |
| Deployment / Persistence | Cloud Run services, Cloud SQL, PostgreSQL checkpointer | deploy/Dockerfile, deploy/cloud/render.py (L21-L45), src/desk/casework.py (L131-L193) | leased_saver() | Each Cloud Run service is defined with its image, service account, database role and Cloud SQL connection (render.py); desk's case graph checkpoints to PostgreSQL through LeasedSaver, so case state and pending approvals live in PostgreSQL, never in a container |

## What is here

| Path | Content |
| --- | --- |
| `AGENTS.md` | Rules for anyone, human or agent, who changes this directory |
| `planning/` | Plan, requirement register, milestones, decisions, prompts, ledger, evidence |
| `scripts/workflow.py` | Development ledger: status, check, trace, record, milestone, run |
| `db/` | The ledger schema, one SQL file per schema, with the generated grants file and the loader |
| `deploy/` | Container image, the local Docker Compose stack, the cloud deploy and teardown scripts (dry run by default, `--render-only` without Git or gcloud) and the persistence lint |
| `evals/` | The world generator (`world/`), the invoice renderer and extractor (`render/`), the oracles and their transcripts, the independent consistency checker (`checks/`), the demo constraints and the committed development set and demo world |
| `scripts/world_release.py`, `scripts/m2_exit_checks.py` | The release tool that generates a recorded set with its seed file, and the M2 exit checks |
| `scripts/build_release.py`, `scripts/verify_map.py`, `scripts/fixed_schemas.py` | Release-builder skeleton, Capability-to-Code Map verifier, generator of the fixed schema files |
| `spikes/` | The M1 risk spikes: throwaway experiments, not part of the application and kept out of the submission archive (decision record 0034) |
| `src/` | The services: `desk` (case graph, model factory, guardrails), `gate` (approvals and payments, no model) and `servicekit` (what both share) |
| `tests/` | Tests of the ledger, this directory's records, the world generator, the checker, the oracles, the database schema, the scripts and the services |
| `docs/` | The evaluation report source, the slide skeleton and the demo storyboard, kept current from the end of M6 |
| `pyproject.toml` | Project metadata, dependency groups, and linter, formatter and type-checker settings |
| `uv.lock` | The exact version of every package in the dependency groups, for every platform |

## Checks

Run from this directory with Python 3.12 or later. These four commands need no
third-party package; on an interpreter without the locked packages the tests
of the services are skipped, each module with its reason.

```sh
python3 scripts/workflow.py status
python3 scripts/workflow.py check
python3 scripts/workflow.py trace
python3 -m unittest discover -s tests -p "test_*.py"
```

`check` verifies repository hygiene and the integrity of the ledger. `trace`
reports how the requirement register is covered by the checks of
`planning/TEST_PLAN.md` and fails on any gap. The linter, formatter and type
checker run in the locked environment at the versions that `uv.lock` holds
(ruff 0.17.6 and mypy 2.4.1, group `dev`), as the continuous-integration
workflow runs them; the commands are in `AGENTS.md`.

The directory is self-contained: the four commands above work in a copy of it
outside the semester repository and outside Git.

## Deployment

The deployed topology is three Cloud Run services (`desk`, `gate`,
`counterparty`), one Cloud Run job that migrates and loads the database, a
Cloud SQL for PostgreSQL instance with pgvector, Secret Manager secrets and two
Cloud Scheduler jobs (the ticks), all named `csci599-a4-...`. Every container
is built from `deploy/Dockerfile` by Cloud Build. Case state, approvals,
payments and the checkpointer live in PostgreSQL, never in a container.

Prerequisites: an authenticated `gcloud`, a project with billing enabled, and
the owner's three secrets filled in before anything with a cost is created (the
two model keys and the sign-in users of `deploy/seed_users.py`; the deploy
stops and names any that is empty). Run from this directory in the locked
environment (`uv sync --locked`):

```sh
# dry run (the default): prints every command, changes nothing
uv run --no-sync python -m deploy.cloud.deploy --project PROJECT
# the deploy: from a clean checkout of the commit to deploy
uv run --no-sync python -m deploy.cloud.deploy --project PROJECT --live --record deploy-record.json
```

The live deploy enables the APIs, builds and pushes the images, creates what
is missing (accounts, repository, secrets, the SQL instance), deploys and runs
the migration job, then deploys the three services and the scheduler jobs; it
can be run again after a stop. `--recreate-database` drops and rebuilds the
application database before the migration (every row goes, the instance
stays). The record holds the build id and the image digests, with the project
id, the project number and the service URLs redacted.

Further commands, each a dry run unless `--live` is given:

| Command | Purpose |
| --- | --- |
| `python -m deploy.cloud.redeploy --project PROJECT --suffix SUFFIX` | A new revision of each service from the deployed images and configuration |
| `python -m deploy.cloud.monitoring --project PROJECT --channel CHANNEL_ID` | The uptime check and alert policy of `deploy/monitoring/` |
| `python -m deploy.cloud.teardown --project PROJECT` | Removes every resource the deploy creates, then lists what is left |

## Dependencies

`pyproject.toml` declares the runtime dependencies of the services and three
dependency groups, and `uv.lock` pins every package in them: `dev` (ruff and
mypy), `spike` (the packages that the M1 risk spikes import) and `world` (the
packages of the synthetic world that M2 builds). uv installs the dependencies
and the groups, never the project itself.

```sh
uv lock --check
uv sync --locked --group spike --group world
```

`uv lock --check` fails when the lock no longer matches `pyproject.toml`. The
lock admits only releases uploaded before the date in the `[tool.uv]` table, a
cooling window against compromised releases; an exact pin chosen on purpose
inside that window (a2a-sdk, which the plan pins, and ruff in the `dev` group)
is admitted by a date of its own. The continuous-integration workflow runs
`uv lock --check`, then `uv sync --locked --group world`, and runs its checks
through `uv run --no-sync`. Decision record 0032 explains these choices and
the license check of every locked package.
