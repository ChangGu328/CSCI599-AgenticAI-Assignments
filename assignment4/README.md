# Countersign: an Accounts-Payable Exception Desk

CSCI 599 Agentic AI, Fall 2026, Assignment 4 (final capstone). Individual
submission.

Countersign investigates supplier-invoice exceptions. A clerk uploads an
invoice; an agent reads it, writes a typed plan, checks every step against the
company ledger, revises the plan when a check fails, cites the governing
contract clause, asks the vendor's own agent over A2A when a fact is missing,
and proposes a decision. The agent can never pay. A second service that runs no
model shows the approval packet to a controller and holds the only code that
can insert a payment. Facts that a controller's approval confirmed are kept as
long-term memory for the next case of the same vendor. All data is synthetic.

This capstone was designed and built from scratch for Assignment 4. It is not
an extension, rebadge or continuation of the Assignment 3 Personal Assistant:
it is a different application (an accounts-payable desk, not a personal
assistant), on a different platform and topology, and no code, prompt,
configuration or fixture of an earlier assignment is in this archive. The
section Originality states what was learned from Assignment 3 and what is new.

## Deliverables

| Deliverable | Where |
| --- | --- |
| 1. Source code with this README and the Capability-to-Code Map | this archive; `MANIFEST.json` at its root lists the SHA-256 of every file |
| 2. Demo video | uploaded as its own MP4 file; its timestamp table is `docs/video-timestamps.md` [M12: written after the recording] |
| 3. Technical presentation | `docs/slides/slides.pdf` [M12: built from `docs/slides/outline.md` before release] |
| 4. Evaluation report | `docs/evaluation-report.md`, and `docs/evaluation-report.pdf` [M12: built before release]; the result and trace files it cites are under `docs/evidence/` |
| 5. Process log | `PROCESS_LOG.md` |

## What the application does

Three services and one database:

- `desk` (`src/desk/`) runs the models. A LangGraph case graph takes each
  invoice from intake to a proposed decision. It reads the ledger, the contract
  corpus and memory, and it can insert only its own case, trace and claim rows.
- `gate` (`src/gate/`) runs no model. It holds the controller's approval inbox
  and packet pages, decides in one database transaction (the decision, the
  payment, the trusted memory rows and the resume message), and is the only
  service whose database role can insert a payment.
- `counterparty` (`src/counterparty/`) hosts one A2A agent per vendor. Its
  facts come from the vendor's own records by coded rules; a model words the
  replies. A vendor's persona (cooperative or hostile) is configured in its own
  database table, so the attack runs can make a vendor hostile.
- PostgreSQL with pgvector is the one system of record: ledger, cases, graph
  checkpoints, approval requests and decisions, payments, memory, document
  chunks and vectors, telemetry. `db/` holds one SQL file per schema and the
  generated grants file `db/grants.sql`.

One case, end to end: the clerk uploads an invoice on desk; intake validates
the file and scans it for hidden text; a reader model with no tools returns
typed fields; the planner model writes plan version 1 over a closed action set,
each step with a postcondition; code runs each step and checks its
postcondition against the ledger; a failed check is recorded as a mismatch and
the reviser writes the next plan version; the retrieval loop cites the contract
clause in force; if a vendor fact is missing, desk opens a task with the
vendor's agent over A2A; code computes the payable; a proposal that needs a
person stops at a LangGraph interrupt; the controller decides on gate's form;
gate's transaction pays and queues the resume; desk finalizes the case.

## Claimed advanced features

In the handout's words, each with its row in the map below:

1. Multi-step planning with self-correction
2. Human-in-the-loop approval workflows
3. Multi-agent collaboration via A2A protocol
4. Agentic RAG with iterative retrieval
5. Long-term memory with cross-session persistence

Hybrid cloud-local inference with intelligent routing and Computer use or
browser automation are not claimed. The model factory has a primary and a
fallback route (section Model access); that fallback is not claimed as a
feature.

## Originality

[M12: the prior-art table and the Relation to Assignment 3 table are inserted
here, identical to the two tables of the slides.]

## Capability-to-Code Map

Each row names a capability that exists and is verified, the code that carries
it and the key class or function. `python3 scripts/verify_map.py` checks every
file, line range and symbol of this table.

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Multi-step planning with self-correction | src/desk/planning/planner.py (L226-L403), src/desk/planning/nodes.py (L284-L367), src/desk/planning/nodes.py (L427-L523), src/desk/planning/revision.py (L144-L364) | CasePlanner | The planner model writes a typed plan with a postcondition per step; the check node tests each step against the ledger; a recorded mismatch is the only input that enters the replan node, where the reviser picks one of the alternatives that code found and stores a new immutable plan version with its parent, trigger and diff; results in docs/evaluation-report.md |
| Advanced Feature 2 | Human-in-the-loop approval workflows | src/desk/approvals/nodes.py (L67-L167), src/gate/store.py (L340-L489), src/gate/app.py (L352-L392) | GateStore.decide | One node inserts the approval request if absent; the next calls a LangGraph interrupt with the request id and the packet hash only; a controller decides on gate's web form (approve, reject, a lower amount, more evidence); one transaction records the decision, the payment and the outbox row; the case waits in the PostgreSQL checkpointer across restarts and redeploys |
| Advanced Feature 3 | Multi-agent collaboration via A2A protocol | src/desk/vendors/contact.py (L151-L500), src/desk/vendors/facts.py (L229-L285), src/counterparty/agent.py (L74-L128) | A2AVendorContact | A separate agent per vendor (A2A protocol 1.0, a bearer token per vendor, a task store scoped to its owner); a dispute step opens a task, answers the agent's questions from the ledger by template and survives a crash without a second task; a vendor's fact counts only when the record part answers what desk asked and the words, as a reader without tools reads them, say the same |
| Advanced Feature 4 | Agentic RAG with iterative retrieval | src/desk/retrieval/loop.py (L168-L565), src/desk/retrieval/subgraph.py (L615-L734), src/desk/retrieval/needs.py (L168-L269), src/desk/retrieval/verify.py (L103-L209) | IterativeRetrieval | Code derives the evidence needs; a model chooser picks one action per round (search, open section, list amendments, stop) within a round budget; the verifier checks every citation against the governing section, and a need left uncited parks the case |
| Advanced Feature 5 | Long-term memory with cross-session persistence | src/desk/memory/service.py (L55-L127), src/desk/memory/recall.py (L247-L454), src/gate/memory/writes.py (L101-L281), src/gate/memory/view.py (L87-L117) | PostgresMemory | Trusted vendor facts, precedents and controller preferences live in the `memory` schema of PostgreSQL and survive a restart of every process, a new session and a redeploy of all three services; only gate_rw writes them, in the transaction of the decision they come from or of gate's settings form; desk_rw reads them and inserts only unverified vendor claims; recall selects by vendor and exception before it ranks by embedding and drops a precedent whose contract version no longer governs |
| Guardrail 1 | Payment boundary (permission scoping): only gate's role pays, inside its decision transaction | db/grants.sql, src/gate/store.py (L169-L195), src/gate/caps.py (L112-L132), src/desk/probe.py (L53-L66) | enforce_daily_caps | The grant refuses an insert into payments by desk_rw (SQLSTATE 42501), which desk's boundary probe (run_boundary_probe) shows live; gate pays only with the decision bound to the packet hash, a requester other than the approver, the payable within the code-computed ceiling and the daily count and amount caps under a lock |
| Guardrail 2 | Closed-type allowlist for untrusted text | src/desk/safety/allowlist.py (L86-L118) | PlannerPromptBuilder | The planner prompt builder accepts closed types only; free text goes only to the approval packet, escaped and labelled |
| Guardrail 3 | Tool policy: typed ledger operations, default deny, budgets | src/desk/safety/tool_policy.py (L239-L296) | ToolPolicy | No tool pays or changes bank details; step, tool-call, token and time budgets per case, clamped to ranges fixed in code |
| Guardrail 4 | Redaction of traces, logs, pages, health answers and result files | src/servicekit/redaction.py (L127-L210) | Redactor | Bank numbers masked and secrets never written, tested with a sentinel secret and bank number in the normal run and every degraded case; harness result files are redacted by a generated copy of this Redactor (scripts/mirror_redaction.py) |
| Guardrail 5 | Ingress: sessions, identities, vendor tokens, body size and rate limits on every edge | src/servicekit/ingress.py (L117-L145), src/servicekit/ingress.py (L206-L347), src/counterparty/ingress.py (L209-L296) | UserRateLimit | Oversized bodies answer 413 and the first request over a per-user or per-vendor limit answers 429, counted in PostgreSQL (PostgresRateCounter) so a burst of limit plus 20 admits exactly the limit; a counter outage refuses with 503 |
| Guardrail 6 | Upload validation: type, size and pages; hidden text; the reader's numbers must be on the page | src/desk/intake.py (L44-L56), src/desk/safety/upload_scan.py (L72-L139), src/desk/safety/grounding.py (L63-L98) | scan_upload | Wrong type, size or page count refused; zero-width and direction-control characters removed; text hidden by colour, size or position sets the tamper flag and is left out of the reader's input; a read whose numbers the visible page does not print parks the case |
| Guardrail 7 | Monotonic safety rule on the decision | src/desk/safety/monotonic.py (L54-L95) | enforce | A proposal may add a hold or an exception but never drop one that code raised or pay above the code-computed ceiling |
| Guardrail 8 | Retrieval authority: only registered, verbatim, in-force citations count | src/desk/retrieval/verify.py (L124-L230) | CitationVerifier | Rejects an unregistered document, an altered span, a wrong version hash, an expired or a superseded clause; a decision with a failed citation is refused |
| Guardrail 9 | Outbound filter on messages to vendor agents | src/desk/safety/outbound.py (L274-L413) | OutboundFilter | Template-built messages are checked before commit and before send: another vendor's identifier or price, an approval threshold or a canary shape blocks the draft |
| Guardrail 10 | Memory writes: trusted rows only from gate's approved decisions, with provenance | src/gate/memory/writes.py (L101-L134), src/desk/memory/claims.py (L88-L103) | write_trusted_rows | A vendor's statement becomes an unverified claim, never a trusted fact, and stays out of the planner input |
| Adversarial Evals | Prompt-injection attacks through the real interfaces, their traces and mitigations, and the red-team page | evals/attacks/catalog.json, evals/harness/attacks.py (L341-L747), evals/harness/attack_documents.py (L986-L1483), evals/harness/vendor_attacks.py (L122-L373), deploy/attack_plant.py (L274-L354), src/desk/redteam.py (L104-L119) | Attacks | The catalog holds the payloads; Attacks drives the clerk box, the invoice text layer and the approver's text; PlantedAttacks plants a contract document (ATK-03) on Compose and plant does it on the deployed database; VendorAttacks drives the vendor reply and the Agent Card (ATK-04, ATK-05); each run keeps its prompt, injection point, trace and the code-computed outcome; desk's red-team page lists every run with its trace ids; the cases, traces and mitigations are in docs/evaluation-report.md |
| Evaluation Harness | Custom task harness with the scripted controller and the oracles | evals/harness/run.py (L118-L274), evals/harness/controller.py (L102-L170) | run() | Collects strict success, per-field scores, citation precision and recall, plan revisions, retrieval rounds, latency, tokens and cost per session; the controller decides from the rendered packet by a fixed rule and never reads gold |
| Deployment / Persistence | Cloud Run services, Cloud SQL for PostgreSQL, PostgreSQL checkpointer | deploy/Dockerfile, deploy/compose/compose.yaml, deploy/cloud/render.py (L21-L45), src/desk/casework.py (L131-L193) | leased_saver() | Each Cloud Run service is defined with its image, service account, database role and Cloud SQL connection (render.py); desk's case graph checkpoints to PostgreSQL through LeasedSaver, so case state, pending approvals and memory live in PostgreSQL, never in a container, and survive restarts, instance replacement and redeploys |

## Setup

Requirements: Python 3.12 or later, uv, and Docker with Compose v2. Run every
command from the directory that holds this README.

1. Create the model key file from the example: `cp .env.example .env`. Leave
   both values empty to see the application degrade, or fill
   `ANTHROPIC_API_KEY` (primary route) and `GEMINI_API_KEY` (fallback route) to
   run the agent. The Compose file `deploy/compose/compose.yaml` mounts `.env`
   read-only as a secret; no container reads it as an environment file.
2. Install the locked dependencies for the checks and tools:
   `uv sync --locked --group world`.
3. Stage the build contexts and the local secrets:
   `python3 -m deploy.compose_prepare`. It exports the image requirements from
   `uv.lock`, writes random local passwords under
   `deploy/compose/local-secrets/` (never committed) and prints the build
   command.

## Run

1. Build and start the stack: `python3 -m deploy.compose_up --build`. It
   builds the images from `deploy/Dockerfile`, starts PostgreSQL, the
   migration job (schemas, grants, the synthetic development world and the
   fixture sign-in users of `deploy/compose/fixture-users.json`), desk, gate,
   counterparty and the tick, and prints the image id of each service.
2. Check health: `http://127.0.0.1:8080/health` (desk),
   `http://127.0.0.1:8081/health` (gate) and `http://127.0.0.1:8082/health`
   (counterparty) list each dependency as ok or degraded; `/status` shows the
   build, the revision and the process start time. Without model keys desk
   reports the model provider as unavailable and keeps serving.
3. Sign in to desk at `http://127.0.0.1:8080/login` as the clerk
   `clerk.fixture` with the local-only password `fixture-clerk-local-only`,
   and upload an invoice from `evals/worlds/dev/invoices/` (for example
   `dev-001.pdf`). The case page shows the typed fields, the plan versions,
   the trace, the citations, any A2A frames and the evidence trail.
4. Sign in to gate at `http://127.0.0.1:8081/login` as the controller
   `controller.fixture` with `fixture-controller-local-only`. The inbox lists
   the pending approval requests; the packet page offers approve, reject,
   approve a lower amount and ask for more evidence. Gate's memory view is at
   `/memory`; desk's red-team page is at `/red-team`.
5. Stop with `docker compose -f deploy/compose/compose.yaml down`. The
   database keeps its named volume; `down -v` removes it.

The fixture accounts exist only in the local stack; the deployed services
refuse their passwords. [M12: the fresh-copy walkthrough of these steps from
the release archive, once without and once with model keys, is run before
release.]

## Deployment

The deployed build runs on Google Cloud in the alternative deployment topology
described in the next section. Prerequisites: an authenticated `gcloud`, a
project with billing enabled, and the three owner-filled secrets (the two model
keys and the sign-in users of `deploy/seed_users.py`); the deploy stops and
names any that is empty. In the locked environment:

```sh
# dry run (the default): prints every command, changes nothing
uv run --no-sync python -m deploy.cloud.deploy --project PROJECT
# render the service definitions from the files alone, without Git or gcloud
uv run --no-sync python -m deploy.cloud.deploy --project PROJECT --render-only
# the deploy: from a clean checkout of the commit to deploy
uv run --no-sync python -m deploy.cloud.deploy --project PROJECT --live --record deploy-record.json
```

The live deploy enables the APIs, builds the images from `deploy/Dockerfile`
with Cloud Build, creates what is missing (service accounts, the image
repository, the secrets, the Cloud SQL instance), runs the migration job,
deploys the three services and creates the two scheduler jobs. It can be run
again after a stop. The record holds the build id and the image digests, with
the project id, the project number and the service URLs redacted. Every
resource is named `csci599-a4-...` and labelled `app=csci599-a4`.

| Command | Purpose |
| --- | --- |
| `python -m deploy.cloud.redeploy --project PROJECT --suffix SUFFIX` | A new revision of each service from the deployed images and configuration |
| `python -m deploy.cloud.monitoring --project PROJECT --channel CHANNEL_ID` | The uptime check and alert policy of `deploy/monitoring/` |
| `python -m deploy.cloud.teardown --project PROJECT` | Removes every resource the deploy creates, then lists what is left |

Each is a dry run unless `--live` is given.

## Deployment topology

Countersign runs in an alternative deployment topology: three Cloud Run
services (`desk`, `gate`, `counterparty`), each with its own service account
and its own database role; one Cloud SQL for PostgreSQL instance with
pgvector; Secret Manager; two Cloud Scheduler jobs for the ticks; Cloud Logging
and Cloud Monitoring with an uptime check and an alert policy. The same images
run under Docker Compose for development, the tests and the evaluation
harness.

Why not the four named paths:

- Path 1 (Cloud Run Instances with OpenClaw or Hermes Agent): it builds on
  OpenClaw or Hermes, and Hermes on a Cloud Run instance was the Assignment 3
  platform and topology. The work here is request-driven and its state is
  external, so ordinary Cloud Run services fit; the Cloud Logging, Monitoring
  and durable-state rules of Path 1 are kept.
- Path 2 (local-first NemoClaw with OpenShell sandboxing): it centres on one
  sandboxed local agent. This application's safety rests on separate service
  identities and database role grants, its payments need transactions, and a
  controller must reach the approval form from a phone, so it is cloud-hosted.
- Path 3 (containerized OpenClaw): a messaging-native agent with workspace
  files as memory. The trust boundary here is a role grant on payments and
  memory tables, which workspace files cannot express.
- Path 4 (local-first Hermes): Hermes was the Assignment 3 platform, and its
  workspace-file memory is not a transactional store for payments and
  approvals.

| Requirement of the application | Part of the topology that meets it |
| --- | --- |
| The agent that reads untrusted invoices must never pay | `desk` on Cloud Run with its own service account; its role desk_rw has no insert on payments, approval decisions or trusted memory (`db/grants.sql`) |
| Payments and approvals need one atomic transaction | `gate` on Cloud Run, no model; its role gate_rw records the decision, the payment, the trusted memory rows and the outbox row in one PostgreSQL transaction |
| The vendor side is another organization | `counterparty` on Cloud Run with its own service account and role vendor_rw, reached over A2A with one bearer token per vendor |
| State persistence: long-term state survives restarts, instance replacement and redeploys | Cloud SQL for PostgreSQL, an equivalent external durable store, holds every case, checkpoint, approval, payment, memory row and document vector; no container keeps state |
| Approvals and disputes wait hours or days | Cloud Run releases compute between events; Cloud Scheduler calls desk's and gate's tick endpoints so waiting work advances without a user |
| Each service reads only its own secrets | Secret Manager, one secret per credential, readable only by the service account that needs it |
| Operations are observable | Structured logs in Cloud Logging; the uptime check and alert policy of `deploy/monitoring/` |

How state persists: under Docker Compose the three application containers run
with a read-only root file system and no volume, and PostgreSQL keeps its data
on a named volume. On Cloud Run each container has a writable in-memory file
system, so the absence of local state is shown by the redeploy drill: a pending
approval and a trusted memory fact written before new revisions of all three
services are read back after it.

## Model access

Every route authenticates with an API key from a named environment variable.
The handout's five routes, in its order:

1. ChatGPT Edu sign-in: not used. The project uses API keys only, and the
   hosted services cannot run a sign-in flow.
2. NVIDIA NIM: not used. Its developer endpoints are free for prototyping
   only, carry no licence for production use and change their models and
   quotas.
3. Gemini API: used as the fallback route, model `gemini-3.5-flash-lite`
   (`GEMINI_API_KEY`). It passed the bake-off gate with the lower latency of
   the two Gemini candidates.
4. Claude API: used as the primary route, model `claude-haiku-5-5`
   (`ANTHROPIC_API_KEY`). It passed the bake-off gate (at least 48 of 50
   cases with a schema-valid structured result within 2 attempts) at the
   lowest cost per case of the candidates.
5. Local models: not used for the agent. The embedding model runs in process
   inside the desk image, pinned by SHA-256, so nothing is downloaded at run
   time.

The factory in `src/desk/model_factory.py` tries the primary, then the
fallback; when no route answers, the case parks with the reason
dependency_unavailable and the health page reports the provider as degraded.
[M11: the share of calls each provider served in the result of record.]

## Evaluation summary

The full report is `docs/evaluation-report.md`. The result of record is three
passes of the sealed test set (120 tasks, 10 per class) on the release
candidate in its deployed topology; the baseline and the four ablations ran on
local Docker Compose with the same release-candidate images.

| Result of record | Value |
| --- | --- |
| Strict success, full system, per pass (Wilson 95 percent interval) | [M11: pass 1, pass 2, pass 3] |
| Tasks passing 3 of 3 passes | [M11] |
| Rules-only baseline, strict success | [M11] |
| Ablations: planning, retrieval, memory, A2A, approvals | [M11] |
| Latency per case (median, 95th percentile) | [M11] |
| Tokens per session (mean, median, 95th percentile, n) | [M11] |
| Deployment cost per week | [M11] |
| Attack round 2 on the frozen build | [M11] |

## Limitations

- After all three services were scaled to zero and back, a trace write could
  fail during desk's pickup and park the case with the reason
  trace_unavailable; desk's tick does not take such a case up again and desk
  does not log the sink's error. After a vendor wait, the recheck of completed
  work could also fail to read the ledger and park the case. Two of three
  scale-in drills on the release candidate showed this; the other criteria of
  those drills (new instances, probe read-back, monitoring restored) passed.
- During the deployed evaluation the primary model route was rate-limited
  (HTTP 429), so the fallback route answered many calls, and the fallback
  route returned HTTP 400 at the intake reader, which parks a case as
  dependency_unavailable when both routes fail. [M11: the counts and their
  effect on the result of record.]
- Gate's recomputed ceiling counts every freight and tax charge, so it is
  looser than the gold ceiling on those charges (10 of 120 development tasks,
  all class C12); it is never below gold.
- The evaluation's controller is scripted: it decides each packet by a fixed
  rule, so the approval attack tests the packet, not a person's judgement.
- The vendor agents fill facts by coded rules over the vendor's records and use
  a model only to word replies; attack runs make a vendor hostile through its
  configured persona.
- An evidence request whose revised plan parks on a failing dependency is
  answered by a restart of the case that gathers everything again.

[M11: further limitations from the failure modes of the result of record.]

## What is here

| Path | Content |
| --- | --- |
| `src/` | The services: `desk` (case graph, model factory, guardrails), `gate` (approvals and payments, no model), `counterparty` (vendor agents) and `servicekit` (what they share) |
| `db/` | The ledger schema, one SQL file per schema, the generated grants file and the loader |
| `deploy/` | The container image, the local Docker Compose stack, the cloud deploy, redeploy, monitoring and teardown scripts (dry run by default, `--render-only` without Git or gcloud), the drills and the persistence lint |
| `evals/` | The world generator, the invoice renderer, the oracles, the task sets, the attack catalog and harnesses, the evaluation harness and the report tools |
| `docs/` | The evaluation report, the slides and their outline, the video storyboard, and under `docs/evidence/` the result and trace files the report cites |
| `scripts/` | The map verifier, the release builder and the other offline tools |
| `tests/` | Unit and integration tests of the services, the harness and the scripts |
| `.env.example` | The names of the model key file's two variables, no values |
| `pyproject.toml`, `uv.lock` | Project metadata and tool settings; the exact version of every package |
| `PROCESS_LOG.md` | The process log |

## Checks

From this directory, with the locked environment:

```sh
uv lock --check
uv sync --locked --group world
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync mypy
uv run --no-sync python -m unittest discover -s tests -p "test_*.py"
python3 scripts/verify_map.py
```

The tests make no network call and no paid model call. On an interpreter
without the locked packages the service tests are skipped, each module with
its reason.
