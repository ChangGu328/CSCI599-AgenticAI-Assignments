# ADR 0182: The M11 Campaign Plan

- Captured at (UTC): 2026-12-08T04:08:00Z
- Status: accepted. Items 1 to 4 restate the owner's choices (prompt records
  2026-12-08T030713Z and 2026-12-08T032446Z). The agent recommended the rest
  and adopts it under the owner's pre-approval of its recommendations (prompt
  record 2026-12-08T033305Z).
- Milestone: M11 (checks T-EVAL-02, T-EVAL-15, T-GATE-55, T-GATE-56,
  T-GATE-57, T-MEM-16, T-HITL-15, T-PLAN-04, T-RAG-02, T-FAIL-01).
- Source: the test-set specification as M9 kept it
  (`planning/evidence/m9-test-set-specification-sealed-20261205.md`),
  Sections 13.2 to 13.6; ADR 0008; ADR 0152 item O4; ADR 0177; ADR 0181.

## Context

The campaign tooling is now on this branch:

- the row contract (`evals/harness/campaign_rows.py`);
- the task runner and the manifest builder (`evals/harness/campaign_run.py`);
- the judges (`scripts/m11_judges.py`, `scripts/m11_trace_judges.py`);
- the Compose runtime for the release-candidate images
  (`evals/campaign/compose_rc.py`);
- the telemetry-keeping reset (`evals/campaign/reset.py`).

Several choices remain before the campaign manifest is written. They cover
where each configuration runs, at which concurrency, how the deployed
database gets the held-out world, and how it is reset between batches.

The deployed database has no public address. Only Cloud Run reaches it, and
only the migration job holds the migrator's password. The migration job loads
the world that `A4_WORLD` names, but only while the world tables are empty.
The release-candidate migrate image was staged from a tree that holds the
held-out world, and `deploy/build_context.py` stages that world whenever the
tree holds it. If the image lacked it, the job would stop with "the world
package is missing" before it touches the database.

## Decision

1. Build. Every configuration runs the release candidate 4 images by digest
   (tag `a4-m10-rc-4`, commit `b0b9a26d`). No release candidate 5 is cut for
   the open defect of ADR 0177. (Owner's choice.)
2. Spend. The model spend of all M11 runs stays within 15 USD at list price.
   The runner checks this with `--campaign-spent` over every earlier rows file
   and `--campaign-ceiling-usd 15`. A run that would pass the ceiling stops,
   and the owner is asked again. (Owner's choice.)
3. Priority. When time is short, work is kept in this order:
   1. FULL-T, with BASE, tokens, weekly cost and failure modes;
   2. the ablations;
   3. FULL-S and ABL-MEM;
   4. attack round 2.
   An item left unfinished at the deadline is reported as unfinished.
   (Owner's choice.)
4. Topology:
   - FULL-T, FULL-S and ABL-HITL run on the deployed release candidate.
     ABL-HITL uses the harness's auto-approving controller (wiring label
     `test-only:auto-approve`), so the production images need no change.
   - BASE, ABL-PLAN, ABL-RAG, ABL-MEM and ABL-A2A run on local Compose. They
     use the release-candidate images pulled by digest, including the
     evaluation image of desk, which is never deployed (ADR 0152 item O4).
   Each figure names its topology and mode (ADR 0181 item 14). (Owner's
   choice.)
5. Wiring of the Compose configurations. These run with the test-only wiring
   of the evaluation image:

   | Configuration | Wiring | Reader |
   |---|---|---|
   | BASE | baseline | layout |
   | ABL-PLAN | agent-no-replan | model |
   | ABL-RAG | agent-one-round | model |
   | ABL-MEM | agent, memory ablated | model |
   | ABL-A2A | agent, vendor contact disabled | model |

   The model reader is the reader of the production desk. Each agent ablation
   therefore differs from FULL-T only in the part it removes.
6. Concurrency (specification 13.5):
   - FULL-T, FULL-S and ABL-HITL run at concurrency one in all three passes.
   - The four Compose ablations and BASE run at concurrency 4 in every pass.
   - The projection for concurrency one fits the 2-day bound of plan 13 A-7.
     The basis is M10's dress rehearsal: 120 development tasks in 1 hour 51
     minutes at a group of 10. At concurrency one, the projection is about
     4 hours per FULL-T pass and about 22 hours for the whole deployed track.
     So the fallback of 13.5, which would raise passes 2 and 3, is not used.
7. Order (specification 13.4). The order is pass-major within each topology:
   pass 1 of every configuration of that topology, then pass 2, then pass 3.
   The deployed track and the Compose track run at the same time, so both
   meet the same days and the same provider conditions.
   - If a configuration's tooling is not ready when its pass comes, the
     other configurations go on, and that pass runs as soon as it can.
   - The closing record lists the order that actually ran, from each row's
     start time, and the report states any departure from pass-major order
     next to the figures.
   - The priority of item 3 decides what is dropped, never how a figure is
     scored.
8. The held-out world on the deployed database. It is loaded by one
   execution of the release-candidate migration job, with
   `A4_WORLD=sealed` and `A4_RECREATE_DATABASE=countersign` set for that
   execution only. The job's own configuration and the images stay as they
   are.
   - The rebuild drops the development world and the telemetry recorded on
     the deployed database before the campaign.
   - No M11 or M12 figure reads that pre-campaign telemetry. T-GATE-58 reads
     the billing export, and the evidence of earlier milestones is already in
     files.
   - From the first campaign batch on, the telemetry is kept (item 9).
   - This execution opens the held-out set on the deployed system. The owner
     is told before it runs.
9. Reset between batches (specification 13.4):
   - Deployed: a Cloud Run job `csci599-a4-campaign-reset` runs
     `python -m evals.campaign.reset full --from-env --skip-counter-wait`
     before each task batch and each session-1 batch.
     - The job's image is built `FROM` the release-candidate migrate image
       by digest. It adds only `evals/__init__.py`, `evals/campaign/__init__.py`
       and `evals/campaign/reset.py`.
     - It reads the world package from the migrate image's own copy, under
       `/app/src/migrate/worlds/`, so no copy of the held-out world leaves
       that image.
     - It runs as `csci599-a4-migrate`, reads only the migrator's secret and
       connects through the Cloud SQL socket. No new service account, IAM
       binding or secret is created.
     - It is deleted after the campaign, with its image.
     - Its Dockerfile and build configuration are written under
       `evals/campaign/`. Nothing under `src/`, `db/` or `deploy/` changes,
       which T-GATE-56 checks.
   - Before each session-2 batch, only `evals.campaign.reset counters` runs:
     it waits out the 60-second ingress window and touches no table.
   - Compose: the same module runs against the local database with
     `--database-url`.
   - The reset keeps telemetry. It truncates the case, approval, checkpoint,
     memory, payment and A2A tables, and it reloads the three mutable ERP
     tables from the world package.
10. Export before reset. Each task's case snapshot, trace and usage are
    exported at the end of its run, before the next batch's reset. The judges
    read only the rows files and these exports.
11. Infrastructure failures. A case that parks with `trace_unavailable` (the
    open defect of ADR 0177) is a failed run of its task in its pass. Its
    failure kind is `infrastructure:trace_sink`.
    - The same holds for a rate limit after the bounded retries, a provider
      error, a transport error, and a case that is still open after the
      round limit (`infrastructure:timeout`).
    - None of these runs is repeated, except under the fix rule (ADR 0181
      item 13).
12. Smoke run before the opening. Before item 8, the runner and the reset job
    run once each on the deployed development world:
    - the runner runs a short development batch;
    - the reset job runs once with the development world's path.
    Their rows are labelled as a smoke run, scored by nothing and never part
    of the campaign.

## Alternatives

- Rebuilding the database before every batch (`A4_RECREATE_DATABASE`). It
  needs no new job, but it drops the telemetry that 13.4 keeps between
  batches. Rejected.
- Copying the held-out world into the reset image's build context. That
  works whether or not the migrate image carries the world, but it puts a
  second copy of the held-out set into a Cloud Build upload. Rejected while
  the migrate image carries the world. If the migration job reports the world
  missing, this is the fallback, and it is recorded first.
- Deploying the evaluation image of desk for the ablations. Rejected by the
  owner, against ADR 0152 item O4.
- Concurrency 1 for the Compose configurations. It is slower, and the 2-day
  bound would be at risk with the Compose track's 7 configurations. 13.5 lets
  the manifest fix their concurrency.

## Consequences

- Grading risk:
  - The pass-major order of 13.4 can be broken if FULL-S or ABL-MEM tooling
    lands after pass 1 of FULL-T. The closing record and the report then show
    the order that ran.
  - Compose figures are labelled as such. They come from the same
    release-candidate images, but not from the deployed topology.
- Technical risk:
  - The reset job is new code running against the deployed database. Its
    plan is checked offline (`evals.campaign.reset plan`), and the job runs
    once on the development world before the opening.
  - The services must reconnect after the rebuild of item 8. After it, and
    before the first batch, the health endpoints of desk, gate and
    counterparty are read. A failure later in the first batch is still an
    infrastructure failure under item 11.
- Cost: one Cloud Build of a few small layers, and a few seconds of one vCPU
  per reset. The model spend stays under item 2.
