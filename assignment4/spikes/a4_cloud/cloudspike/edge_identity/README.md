# Spike A-8: identity tokens on the service edges

Runs after spike A-4, on its two services. Check T-GATE-31; check T-DEP-02 also
reads its record.

## Assumption

Cloud Run identity tokens authenticate the service-to-service edges of ADR 0014
(plan Section 13, A-8). If it is false, those edges use a shared secret from
Secret Manager instead.

## Numeric gate (plan Section 13; pass condition of T-GATE-31)

On each of the three edges, gate to desk, scheduler to desk and scheduler to
gate, calls without the caller's identity token are refused and calls with it
are accepted, in 10 of 10 calls each.

The threshold is fixed. `--calls` defaults to 10 and the probe refuses a lower
value; a higher value still needs every call in each mode to behave, so the
gate never reads fewer than 10 of 10 as a pass. Each condition records the
calls made and the 10 required.

## How it works

- Both services deny unauthenticated calls at the platform
  (`--no-allow-unauthenticated`, `--invoker-iam-check`). The deploy lets gate's
  account and the scheduler's account invoke desk, and the scheduler's account
  invoke gate (and desk's account invoke gate, for spike A-1).
- `calls.py` makes the calls: `calls` POSTs without an `Authorization` header,
  then `calls` with an identity token that the caller's service account mints
  from the metadata server for the target's URL. A call counts as refused when
  its status is 401 or 403 and no container answered (every answer of the
  spike's containers carries the header `x-spike-service`), and as accepted
  when it is 2xx and the target's container answered.
- Gate to desk: gate makes the calls from inside its service, under its own
  account, when the probe asks it (`POST /probe/edge-calls`); the target is
  desk's `/edge/resume`.
- Scheduler to desk and to gate: `sched.py` is the one-off job
  `csci599-a4-spike-sched`, under its own account; its targets are the
  `/edge/tick` endpoints. The probe passes the target URLs and a run id as
  environment overrides of one execution, and the job prints one JSON line,
  which the probe reads back from Cloud Logging by its run id.

## Running

Offline: `tests/test_cloud_edges.py` runs the calls against a fake platform
that answers 403 itself unless the token was minted for the service's URL, runs
the scheduler job's `main` with that transport, drives gate's endpoint, and
evaluates the gate. Command: see the
[shared README](../../README.md#offline-tests).

Live, after spike A-4:

```sh
uv run --locked --no-sync python spikes/a4_cloud/probe.py a8 --project PROJECT_ID --out A8.json --live
```

## What it records, and where

One JSON file at the path given by `--out` (schema `a4-spike-result/1`): the
service descriptions, the scheduler execution, and per edge the statuses
without and with the token, the refused and accepted counts and how many
answers came from a container, and the gate with one condition per edge. The
gate-to-desk results enter the record as soon as they are measured, so a
failure of the scheduler step keeps them. The coordinator keeps it under
`planning/evidence/`.
