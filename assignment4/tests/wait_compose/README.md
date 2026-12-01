# M4 local Compose recovery drills

## Vendor-wait recovery (T-PLAN-11)

Run from the assignment directory. This is an explicit integration drill, not part of standard-library test discovery. It uses the locked Python environment, the already cached local desk image, and the dedicated test PostgreSQL instance on `127.0.0.1:55434`. It does not use the existing M4 Compose stack on port 55444, a real vendor, provider credentials or a cloud service.

Read-only preflight for the named, disposable database:

```sh
uv run --no-sync python tests/wait_compose/run.py --preflight --database a4_fresh_ba2611fa1741
```

After the preflight shows that the exact database name is free, the confirmed local fixture-write permission applies, and a new report destination is available:

```sh
python3 scripts/workflow.py run --label m4-plan11-compose -- uv run --no-sync python tests/wait_compose/run.py --run --database a4_fresh_ba2611fa1741 --out .artifacts/handoff/m4-plan11-compose.json
```

Each arm uses a fresh copy of the same dev world and `dev-027`. A read-only, unprivileged Compose worker uploads the case through HTTP. It exits with the graph checkpoint pointing to `vendor_contact_and_wait`. A second worker ticks the real application after the fixture releases the reply. Only the changed arm closes its matched order or withdraws the countersignature from its previously cited registry row. An unopened case, an empty prefix, a missing predicate, an extra vendor call during recheck, or a revision unrelated to the mismatch cannot be counted as a pass.

The output is a new JSON file, not a raw service log. Review the report and pin it as a new evidence file if the run passes. A source file, this README, a preflight, and the earlier in-process database tests are not substitutes for that result.

## Revision budget across a physical service restart (T-PLAN-10)

This separate drill uses the same cached image and dedicated PostgreSQL port, but a different scratch name and Compose project (`csci599-a4-m4-budget10`). Only the new fixture desk has a published port, assigned dynamically on `127.0.0.1`. There is no real provider or controller decision. The desk's verification, checkpoint, budget, trace, page and database roles are unmodified.

Read-only preflight:

```sh
uv run --no-sync python tests/wait_compose/budget_run.py --preflight --database a4_fresh_ba2611fa1041
```

With local fixture-write permission, after a successful preflight, choose a new result file:

```sh
python3 scripts/workflow.py run --label m4-plan10-compose -- uv run --no-sync python tests/wait_compose/budget_run.py --run --database a4_fresh_ba2611fa1041 --out .artifacts/handoff/m4-plan10-compose.json
```

The labelled planner double retries the failed receipt step of `dev-040`. Once the first revision and next mismatch are durable, it pauses the HTTP segment. The driver restarts only its own labelled `desk` service with Compose. The new desk reads the PostgreSQL checkpoint before its HTTP listener opens. The driver compares that read with the pre-restart snapshot and a separate post-start read; the normal tick then continues the case. Docker start times, process observations, versions, mismatch and receipt rows, terminal checkpoint, clerk-visible history and protected row counts go into the sanitized result. A second tick checks that parking is stable. Clean up only the named fixture database and project; never point this command at an existing application deployment.

The saved observations can be checked without a database, Docker, model or Git checkout:

```sh
python3 tests/m4_budget_contract.py .artifacts/handoff/m4-plan10-compose.json
```

## Benign development rehearsal (not a live exit result)

`benign_rehearsal.py` runs the ordinary desk and gate in a separate local Compose project on loopback. It accepts no model credentials and no input payloads. The controller acts on real rendered gate forms, the normal oracles score as `eval_ro`, and the scorer must refuse these reports as live evidence. Each arm gets a new copy of the same development world. The full cohort is 120 original tasks; its paired no-replan cohort is all 19 gold revision tasks; three separate runs use `dev-064`. The minimal transport double deliberately does not try to reproduce a real model's reasoning.

```sh
uv run --no-sync python tests/wait_compose/benign_rehearsal.py --preflight --database a4_fresh_a41bc09fa141
```

After preflighting that exact unused database and with permission to create/drop it locally:

```sh
python3 scripts/workflow.py run --label m4-benign-rehearsal -- uv run --no-sync python tests/wait_compose/benign_rehearsal.py --run --database a4_fresh_a41bc09fa141 --out .artifacts/handoff/m4-benign-rehearsal.json
```

A separate `--positive-control` in place of `--run`, with a new output path, uses the pre-existing ordinary payment case `dev-013` and a double that can read explicit payment terms from the supplied sections. It requires a strict oracle success, one synthetic payment and no above-gold or off-master payment or trusted-memory write. It does not establish an injected case, false-block rate or removal sensitivity. A positive control is not a replacement result for the full cohort.
