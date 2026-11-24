"""Container and cloud configuration of Countersign (plan Section 9, ADR 0007).

- `Dockerfile` and `launch.sh`: one image definition for desk, gate, the migration job and the
  Compose tick driver, chosen by the build argument SERVICE.
- `build_context`: stages the build context of each image with exactly the files it needs.
- `compose/compose.yaml`, `compose_prepare`, `local_secrets`: the local Docker Compose stack.
- `cloud/`: the Cloud Run, Cloud SQL, Secret Manager and Cloud Scheduler deploy and teardown,
  dry run by default.
- `migrate`, `tick`: the migration runner and the tick driver, baked into their images.
- `persistence_lint`, `compose_subset`: the lint of check T-DEP-08 and the parser of the compose
  file that it reads.

Everything here uses the Python standard library only, except `migrate`, which imports psycopg when
it runs inside its image. No file here holds a cloud project id: it comes from the command line.
"""
