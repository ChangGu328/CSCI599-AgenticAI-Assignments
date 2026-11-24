# Spike A-1: A2A protocol 1.0 between the two services

Runs after spike A-4, on its two services with the default CPU allocation
(request-based billing). Check T-GATE-10; check T-DEP-02 also reads its record.

## Assumption

`a2a-sdk` 1.3.1 serves and calls protocol version 1.0 between two Cloud Run
services with default CPU allocation and a database task store, and no work
depends on background CPU (plan Section 13, A-1). If it is false, the fifth
feature is cut (ADR 0004) and the vendor boundary becomes a plain authenticated
service.

## Numeric gate (plan Section 13; pass condition of T-GATE-10)

1. 20 of 20 round trips on a2a-sdk 1.3.1.
2. The captured methods (SendMessage, GetTask, CancelTask) and the version
   header equal the protocol 1.0 names.
3. After a forced new revision, GetTask returns the task from its database row.
4. The record states one choice, blocking sends only or instance-based billing
   with its weekly USD cost, and the first A2A go or no-go.

## How it works

- `server.py` (gate) serves the SDK's own agent card route and JSON-RPC route
  (`/a2a`) with `DefaultRequestHandler`, compatibility with protocol 0.3 off,
  and `DatabaseTaskStore` on `vendor.tasks` with table creation off (the
  migration job created the table). The agent is a deterministic stand-in for
  the vendor side: it asks which delivery note covers the invoice (the task
  parks in input-required) and confirms after the answer. No model runs. The
  card names the URL the caller reached, read from the request.
- `client.py` (desk) runs one scenario per call of `POST /probe/a2a` with the
  SDK's own client: card resolution, then a JSON-RPC client with streaming off,
  so every send is a blocking SendMessage. Scenarios: round-trip (send to
  input-required, follow-up to completed, GetTask), park, resume (GetTask on
  the parked task, follow-up, GetTask) and cancel (send, CancelTask, GetTask).
  Desk calls gate with an identity token of its own service account.
- `capture.py` records each exchange from httpx event hooks: the JSON-RPC
  method or the card's GET path, the `A2A-Version` request header, the status,
  and the revision and process that answered (gate names them in response
  headers). No body and no credential is kept.
- `probe.py` (local) runs 20 round trips; then park, a forced new revision of
  gate (`gcloud run services update --update-env-vars`), resume, and a read of
  the task's database row on gate (`GET /probe/task-row`); then cancel. It
  evaluates the gate and proposes the choice: blocking sends only, when every
  condition passed (nothing ran after a response on request-based billing).

## Running

Offline: the SDK's server and client run in process over an ASGI transport in
`tests/test_cloud_a2a.py` (round trip, cancel, a parked task completed by a
second app instance that shares the store, the card URL, the refusal of a
request without the version header, desk's endpoint); the gate evaluation is in
`tests/test_cloud_probes.py`. Command: see the
[shared README](../../README.md#offline-tests).

Live, after spike A-4:

```sh
uv run --locked --no-sync python spikes/a4_cloud/probe.py a1 --project PROJECT_ID --out A1.json --live
```

The forced revision changes one environment variable of gate, a service of the
approved list; it creates no resource.

## What it records, and where

One JSON file at the path given by `--out` (schema `a4-spike-result/1`): the
service descriptions before and after, both services' health (`GET /health`:
SDK versions, task store class; an answer that the service's own container did
not give is marked as not measured, with the reason, and fails the conditions
that read it), every scenario with its states and wire capture, the forced
revision case (revisions before and after, the task row), the gate, and the
`choice` block with the go or no-go. The coordinator keeps it under
`planning/evidence/`; the decision record takes the choice from it.
