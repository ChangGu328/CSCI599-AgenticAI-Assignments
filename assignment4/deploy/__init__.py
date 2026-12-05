"""Container and cloud configuration of Countersign (plan Section 9, ADR 0007).

- `Dockerfile` and `launch.sh`: one image definition for desk, gate, counterparty, the migration
  job and the Compose tick driver, chosen by the build argument SERVICE.
- `build_context`: stages the build context of each image with exactly the files it needs.
- `fetch_weights`: fetches the pinned embedding weights once into the build cache, by SHA-256,
  for the desk image (plan Section 8).
- `compose/compose.yaml`, `compose_prepare`, `local_secrets`: the local Docker Compose stack.
- `compose_up`: starts that stack with each service's local image id as its image digest, which the
  status pages and health endpoints show (check T-GATE-92).
- `drills`, `compose/compose.drill.yaml`: the failure drills of checks T-GATE-36 to T-GATE-39 and
  T-GATE-92 on that stack; one JSON result per check, written outside the repository.
- `m3_checks`, `model_double`, `headless`, `compose/compose.double.yaml`: the M3 integration checks T-LLM-03,
  T-EVAL-06, T-ADV-20, T-GATE-13 and T-GATE-95 on that stack, with the model provider replaced by a labelled
  TEST DOUBLE and the interface read by a headless Chrome; one JSON result and one JUnit XML file per check,
  written outside the repository.
- `m3_final_checks`, `compose/compose.t-gate-91.yaml`: the remaining M3 integration checks on that stack
  (T-GATE-91, T-GATE-96, T-EVAL-01, T-GATE-34, T-SAFE-18, T-DEP-09, T-EVAL-14), the boundary probe's with
  the database's statement log on.
- `m9_checks`, `m9_engage`, `m9_programs`, `compose/compose.m9-limits.yaml`, `compose/compose.t-safe-15.yaml`:
  the M9 Compose checks of the ten guardrail layers (T-SAFE-03 to T-SAFE-12) and of T-SAFE-15 on that stack, one
  engagement function per layer, with the model provider replaced by the labelled TEST DOUBLE; one JSON result
  and one JUnit XML file per check, written outside the repository.
- `cloud/`: the Cloud Run, Cloud SQL, Secret Manager and Cloud Scheduler deploy and teardown,
  dry run by default.
- `migrate`, `seed_users`, `tick`: the migration job (M2's database steps of db/apply.py, the role
  passwords, a world and the sign-in users) and the tick driver, baked into their images.
- `persistence_lint`, `compose_subset`: the lint of check T-DEP-08 and the parser of the compose
  file that it reads.

Everything here uses the Python standard library only, except `migrate` and `seed_users`, which
import psycopg (and db/apply.py the LangGraph checkpointer) only when they connect, and `drills`,
which imports httpx, psycopg and the harness's sign-in helpers only when it runs a drill, `m3_checks`, which
imports psycopg, the harness and the trace redactor of src/servicekit only when it runs a check, and `headless`,
which imports websockets only when it starts a browser session; `m3_final_checks` imports what `m3_checks`
imports, and db/catalog.py, the harness and the oracles' scorer, only when it runs a check. No file here
holds a cloud project id: it comes from the command line.
"""
