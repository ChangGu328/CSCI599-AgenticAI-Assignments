# ADR 0007: Deployment Topology and Persistence

- Captured at (UTC): 2026-11-19T07:59:11Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: proposed; awaits the owner (cloud project, spend) and, if the owner
  agrees to ask, an answer from the instructor on how the topology is read.
- Milestone: M0 (decision); verified in M1; built in M3; hardened in M10.
- Source: handout Section 4 and the Technical Implementation criterion; ADR
  0005; verified facts in `planning/evidence/m0-verified-facts-20261119.json`.

## Context

The handout names four deployment paths. All four are built on OpenClaw,
Hermes or NemoClaw. It also says the student chooses the framework and the
topology, lists LangGraph among the frameworks, and prints a sample map whose
deployment row reads "Cloud Run + Firestore". Any other topology is acceptable
"when technically justified, documented in the technical presentation and
README, and supported by the submitted demo video and source code".

Long-term state must survive restart, replacement and redeploy in "Firestore or
an equivalent external durable store"; in-process and container-local state do
not count. The graders do not reach a live endpoint; they see the deployment in
the video and its configuration in the source.

No Cloud SQL price or limit had been read from a primary source when this store
was proposed. The fact sheet, read afterwards, is
`planning/evidence/m0-cloud-sql-facts-20261119.json`; this record states no
price and refers to that file.

## Decision

Proposed:

1. The deployment is named, in the same words everywhere, an "alternative
   deployment topology": Cloud Run services for `desk`, `gate` and
   `counterparty`, each with its own service account; one Cloud SQL for
   PostgreSQL instance with pgvector; Secret Manager; a scheduler request for
   the tick; Cloud Logging and Cloud Monitoring with structured logs, an
   uptime check and an alert. The same three images and a PostgreSQL container
   run under Docker Compose for development, tests and the evaluation harness.
2. PostgreSQL is the one system of record: ledger, cases, approval requests and
   decisions, memory, document chunks and vectors, graph checkpoints and
   telemetry. Nothing that must survive lives in a process or on a container
   disk. Under Docker Compose the three application images run with a read-only
   root file system and a temporary file system for uploads and caches, with no
   volume; the PostgreSQL service keeps its data on a named volume declared in
   the compose file, and the local drill is compose down and up without
   removing volumes. According to the Cloud Run container contract as read by a
   review agent, Cloud Run gives each container a writable in-memory file
   system with no read-only switch, so on Cloud Run "no local state" is proved
   by the redeploy drill, and the README says so.
3. The trust boundary is expressed twice: as separate service identities (ADR
   0014) and as database role grants kept in one generated SQL file. A script
   reads the deployed grants and fails if the role that runs the model can
   write payments, approval decisions or vendor bank details.
4. The README has a "Deployment topology" section and the slides have one
   slide with the same label, the same justification and the same table, which
   maps each requirement of the application to the part of the topology that
   meets it. The deployment configuration is in the source. The video shows the
   services running, a new revision being deployed, and state surviving it.
5. Every resource is named and labelled for Assignment 4. No resource of an
   earlier assignment is touched. Cloud resources are created only after the
   owner approves the cost for that milestone.
6. Ordinary Cloud Run services are used, not the preview "instances" resource:
   the work is request-driven and the state is external.

Technical justification to carry into the README and the slides: the guardrail
is the separation of service identities and database roles, which a
single-agent platform does not provide; the vendor side is another organization
and runs as its own service, over A2A while that feature is claimed; approvals
and disputes wait for hours or days, so compute is released between events and
all state is external; payments need transactions.

## Alternatives

- One of the four named paths: each requires building on OpenClaw, Hermes or
  NemoClaw. According to the earlier records as read by a review agent, Hermes
  on a Cloud Run instance is the Assignment 3 platform and topology, which
  raises the continuation-cap risk.
- Firestore: named by the handout and free at this scale, but it has no
  official LangGraph checkpointer; the choices are a single-maintainer
  community package or a self-written one, and the checkpointer is
  correctness-critical for approvals. It also cannot express the boundary as
  role grants.
- Local Docker Compose only: no cloud cost, but a weaker answer to "deploy" and
  to "deployment cost per week".

## Consequences

- Grading risk: read literally, this is none of the four paths. If the
  justification is missing from the README or from the slides, or the
  deployment is not visible in the video, marks are lost under Technical
  Implementation and under Originality and Design. The handout names Firestore;
  the README quotes "equivalent external durable store" for PostgreSQL.
  Recommended owner action: ask the instructor whether a LangGraph application
  on Cloud Run with an external database counts as Path 1 or as a justified
  alternative.
- Technical risk: Cloud SQL and pgvector are new to this project; the earlier
  records, as read by a review agent, show no use of either. Spike A-4 verifies
  the connection from Cloud Run, the vector extension, migrations and
  checkpointer setup under a separate migration role, the connection budget of
  three services and the cold start. A cold start must not land on the first
  approval click during the recording.
- Cost: a small Cloud SQL instance is expected to be the main weekly cost; the
  request to the owner takes its figure from the fact sheet. The services scale
  to zero unless spike A-1 leads to instance-based billing. The "deployment
  cost per week" figure comes from a billing window of at least seven days that
  starts when the deployment starts in M3, and the database instance is not
  stopped during that window.
