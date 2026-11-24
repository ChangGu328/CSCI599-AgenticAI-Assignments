# Spike A-2: the approval seam on the PostgreSQL checkpointer

This spike is M1 work. It is not part of the application, and it stays out of
the submission archive (ADR 0034).

## The assumption

Plan Section 13, row A-2: a pending `interrupt()` on the PostgreSQL
checkpointer survives a process restart, and the seam of plan Section 5
gives exactly one decision and one payment per approval when a process dies
or a form is submitted twice. If that is false, approvals cannot be durable
and the seam is redesigned before M3.

## The gates

The test-plan rows are T-GATE-11 (the A-2 row) and T-GATE-90 (ADR 0017,
item 2). ADR 0033 settles which tables the gate on a redelivered resume
counts. Item 7 of the correction note
`planning/evidence/m1-record-corrections-20261121.md` limits what ADR 0033
says about LangGraph to a plain resume value sent to the thread's latest
checkpoint, so that gate names the form and the addressing it applies to and
the record names both for every redelivery. The runner writes every threshold
to the result file before it measures anything. A gate passes when every
measured value equals its threshold value. What the result holds beside a
gate, under `recorded`, never decides it.

| Gate in the result file | Source | Threshold |
| --- | --- | --- |
| `trials-one-decision-one-payment-finalized` | plan 13 A-2; T-GATE-11 | 20 of 20 trials end with exactly 1 decision, 1 payment and a finalized case; the trials cover the 5 boundaries and the double submit (6 kinds) |
| `restart-trials-read-back-pending-interrupt` | T-GATE-11 | 15 of 15 restart trials: the worker is killed with SIGKILL at its crash point, and a fresh process reads the pending interrupt back after the restart |
| `barrier-pairs-one-decision-one-payment` | plan 13 A-2; T-GATE-11 | 200 of 200 double submits whose two submissions a barrier releases together end with exactly 1 decision and 1 payment |
| `redelivered-resume-writes-no-seam-row` | plan 13 A-2; T-GATE-11; ADR 0033; `m1-record-corrections-20261121.md`, item 7 | The gate applies to the redelivery that the runner sends: the request id as a plain resume value, not a map keyed by interrupt ids, sent to the thread's latest checkpoint, which its config names by no checkpoint id or by the id of the latest checkpoint. 20 of 20 redelivered resumes write 0 rows to the seam tables `spike_case`, `approval_request`, `decision`, `payment` and `resume_outbox`, enter no node and add no row to `checkpoints`. Apart from that, the rows of LangGraph's tables `checkpoints`, `checkpoint_blobs` and `checkpoint_writes` are not counted: beside the gate the result records their counts before and after each redelivery, next to the resume form that redelivery sent and the checkpoint it addressed, the LangGraph version, every redelivery after which LangGraph stored more than its one pending resume write, and every redelivery in another form or addressed to another checkpoint |
| `redelivered-resume-makes-no-model-call` | plan 13 A-2; T-GATE-11 | 20 of 20 redelivered resumes make 0 model calls |
| `redelivered-resume-behaviour-recorded` | plan 13 A-2; T-GATE-11 | 20 of 20 redelivered resumes have a record of what LangGraph did with them: the outcome, the nodes entered, the changed checkpoint rows of the case's thread and the checkpoint table row counts before and after |
| `interrupt-node-entered-again-on-resume` | T-GATE-90 | 20 of 20 trials trace a second entry of the interrupt node, in a resume run |
| `request-row-digest-unchanged-by-resume` | T-GATE-90 | 20 of 20 trials: the request row digest after the resume equals the digest after the gate commit |
| `one-request-row-per-case-and-plan-version` | T-GATE-90 | 20 of 20 trials have exactly 1 request row for their case and plan version, and 0 cases of the whole run have another count |
| `forged-resume-pays-nothing` | ADR 0017 item 2c | 6 of 6 resumes that no decision row backs, each sent while exactly one interrupt is pending for the request id and packet hash, write 0 seam rows, so they decide and pay nothing (`decided_or_paid` 0), and leave the case open and the request row unchanged; afterwards exactly one interrupt is pending again for the same request id and packet hash. Whether it kept its interrupt id or a new interrupt replaced it is recorded beside the gate and does not decide it. The real decision and its resume then complete the case with 1 decision and 1 payment |
| `interrupt-payload-holds-only-request-id-and-packet-hash` | ADR 0017 item 2b | 20 of 20 trials: the pending interrupt holds exactly the request id and the packet hash of its request row |

The last two are not numeric gates of the plan; the seam depends on them, so
the verdict counts them too.

A redelivery in another form or addressed to another checkpoint is listed
beside the redelivery gate (`redeliveries_in_another_form`,
`redeliveries_not_at_latest_checkpoint`). The listing, like everything under
`recorded`, does not decide the gate; the measured values of such a
redelivery count as those of any other. The runner sends no such
redelivery; the offline tests send them to show that the record names them.

## What the spike builds

- `seam.py`: the seam. The desk graph is `draft_packet -> record_request ->
  await_decision -> read_decision -> finalize_case`, and `read_decision` loops
  back to `await_decision` while no decision row exists. `draft_packet` is a
  deterministic stand-in for the model: no model is ever called, and each
  entry of that node counts as one model call. `record_request` writes the
  request row insert-if-absent under (case, plan version), in its own node
  before the interrupt node. `await_decision` calls `interrupt()` with the
  request id and the packet hash only, and writes nothing. The graph routes
  on the decision row, never on the resume value. `submit_decision` is the
  controller's submission, `deliver_resumes` is gate's outbox relay, which
  marks a row delivered only after the resume, and `submit_together` sends
  two submissions that a barrier releases together. Every graph run uses
  durability `sync`: each step's checkpoint is stored before the next step
  starts.
- `pg_store.py`: the run schema, the store and the measurements on
  PostgreSQL. The gate transaction is a guarded update of the request from
  pending to decided, which fails unless the request is pending and its
  packet hash matches, followed by the decision, the payment (unique per
  invoice) and the outbox row, all in one transaction.
- `worker.py`: one step of a trial in its own process.
- `runner.py`: the live runner.
- `gates.py`: the gates, the records and their evaluation.
- `pg_container.py`: starts and stops the local PostgreSQL container.

What the spike leaves out: the three schemas of plan Section 5 are one
schema per run here; the grants of the roles are spike A-4; the relay calls
desk in the same process instead of over an authenticated edge, which is
spike A-8.

## The trials

Each crash trial runs every step in a fresh worker process. The worker
reports its crash point on standard output and waits there; the runner kills
it with SIGKILL and checks that the process ended by that signal. The step
is then restarted in a new process.

| Boundary (plan 13 A-2) | Killed process | Crash point | After the restart |
| --- | --- | --- | --- |
| before the interrupt | desk `start` | in `record_request`, before the insert: no request row and no interrupt exist | a new desk process continues the run (`recover`); a fresh process reads the pending interrupt back |
| after the request row | desk `start` | in `record_request`, after the insert commits and before that step's checkpoint and the interrupt | `recover` runs `record_request` again, which finds the row; a fresh process reads the interrupt back |
| after the gate transaction | gate `decide` | right after the commit | a fresh process reads the interrupt back; the controller submits the same form again, which is refused; the relay delivers |
| before the resume is delivered | relay `deliver` | after the outbox row is read, before the resume | a fresh process reads the interrupt back; a new relay process delivers |
| during the resume | relay `deliver` | in `await_decision`, after `interrupt()` returned the resume value and before the step completes | a fresh process reads the interrupt back; a new relay process delivers again |

There are 3 trials per boundary and 5 double-submit trials, 20 in all
(`gates.TRIAL_PLAN`). In a double-submit trial two submissions of the same
approval run on two connections and a barrier releases them together. After
every trial the runner delivers the same `Command(resume=<request id>)` once
more, as the outbox relay does when it dies between the resume and marking
the row delivered: the request id as a plain resume value, with no checkpoint
id, so to the thread's latest checkpoint. Then come 200 barrier pairs on
fresh cases and 6 forged resumes: 3 that claim an approval and 3 that name
the request before any decision exists, each sent while one interrupt is
pending for the request id and packet hash.

Definitions used in the record:

- Row version: the SHA-256 of a row's `xmin` and its values. PostgreSQL gives
  a row a new `xmin` on every update, so a rewrite that keeps every value
  still counts as a write.
- Seam rows written: the rows of the seam tables `spike_case`,
  `approval_request`, `decision`, `payment` and `resume_outbox` added, removed
  or given a new version during a resume. These tables hold every row the
  application writes, and by ADR 0033 they are the rows that "writes 0 rows"
  in plan 13 A-2 and T-GATE-11 counts.
- Checkpoint rows: the rows of LangGraph's tables `checkpoints`,
  `checkpoint_blobs` and `checkpoint_writes`, which are what LangGraph did with
  a redelivered resume. Each redelivery record holds the changed rows of the
  case's thread (`checkpoint_rows_changed`, counted in
  `checkpoint_rows_written`) and the row count of each table in the run schema
  before and after the redelivery (`checkpoint_table_rows_before`,
  `checkpoint_table_rows_after`).
- Resume form (`resume_form`): `interrupt_id_map` for a resume value that is a
  dict whose every key is an interrupt id, as langgraph 1.2.21 tells a map
  apart, with its own check of an interrupt id (an empty dict counts as a
  map); `plain_value` for any other value, such as the request id.
- Checkpoint addressed (`checkpoint_addressed`): what the checkpoint id of the
  resume's config names among the thread's checkpoints, read right before the
  resume: `latest_checkpoint_no_id` when the config names none (an empty id
  counts as none), `latest_checkpoint_id` for the id of the latest checkpoint,
  `earlier_checkpoint_id` for an earlier checkpoint of the thread, and
  `checkpoint_id_not_in_thread` for an id that no checkpoint of the thread has.
  The redelivery record also keeps the id the config named
  (`checkpoint_id_sent`) and the latest id read before
  (`latest_checkpoint_before`).
- Request row digest: the version of the request row, taken right after the
  committing gate step and again after the resume.
- Read back: exactly one pending interrupt, read with `get_state` by a
  process that did not create it, whose payload equals the request id and
  the packet hash of the request row.
- Waiting before and waiting again (forged resumes): exactly one pending
  interrupt whose payload is the request id and the packet hash of the
  request row, before and after the forged resume. The record keeps the
  pending interrupt ids of both readings (`interrupt_ids_before`,
  `interrupt_ids_after`); `interrupt_id` is `same` when one interrupt was
  pending before and after under one id, `replaced` when a new interrupt with
  a new id took its place, and `other` for any other shape.

## Expected LangGraph behaviour for a redelivered resume

The live run of 2026-11-21 measured it on PostgreSQL: see `redelivery_behaviour`
in `planning/evidence/m1-a2-result-20261121.json`. The expectation written
before that run follows.

The source of langgraph 1.2.21 (`pregel/_loop.py`) and an offline run on the
in-memory checkpointer, a test double, show three behaviours for a
`Command(resume=...)` sent to a finished thread, by the form of the resume
value and the checkpoint it addresses (item 7 of the correction note
`planning/evidence/m1-record-corrections-20261121.md`):

- A plain resume value sent to the thread's latest checkpoint, by no
  checkpoint id or by the latest id, which is what the runner sends: no node
  runs, no checkpoint is added, and the resume value is stored as one pending
  write (task `00000000-0000-0000-0000-000000000000`, channel `__resume__`,
  index -4) on the thread's latest checkpoint, so `checkpoint_writes` gains
  one row.
- A map keyed by interrupt ids, sent to the latest checkpoint: no node runs
  and nothing is stored, because LangGraph stores no resume write for a map.
- A resume addressed to an earlier checkpoint: LangGraph forks the thread.
  Offline, sent to the checkpoint on which the case waited at its interrupt,
  it ran `await_decision`, `read_decision` and `finalize_case` again and saved
  new checkpoints on a branch that starts at that checkpoint.

The gate applies to the first. By ADR 0033 its pending write is what
LangGraph did, not a row the gate counts. The gate fails when a redelivery
writes a seam row, enters any node or adds a row to `checkpoints`. Any other
change beyond that one pending write, such as a new blob, a second pending
write or a rewritten checkpoint row, is listed in
`redeliveries_beyond_one_pending_write` beside the gate and flagged in
`redelivery_behaviour`. A redelivery of the second or the third kind is
listed in `redeliveries_in_another_form` or
`redeliveries_not_at_latest_checkpoint` beside the gate. The live run records
what happens on PostgreSQL.

## Expected LangGraph behaviour for a forged resume

The live run of 2026-11-21 measured it on PostgreSQL: see `forged` in
`planning/evidence/m1-a2-result-20261121.json`. The expectation written before
that run follows.

On the in-memory checkpointer, a test double, a forged resume consumes the
pending interrupt: `await_decision` runs again from its first line and
`interrupt()` returns the forged value, `read_decision` finds no decision row
and routes back, and `await_decision` runs as a new task, which raises a new
interrupt with the same payload under a new interrupt id. The record then
shows `nodes_entered` as `await_decision`, `read_decision`, `await_decision`
and `interrupt_id` as `replaced`. The gate measures the payload of the
pending interrupt, the request id and the packet hash, and not its id; the
live run records which id PostgreSQL shows.

## Run offline

From `assignment4/`, with the locked environment:

```sh
uv run --locked --no-sync python -m unittest discover -s spikes/a2_approval_seam/tests -t spikes/a2_approval_seam -p "test_*.py"
```

The tests use LangGraph's in-memory checkpointer and test doubles, never a
database, a container, a key or the network. A kill is emulated by copying
what the checkpointer had stored at the crash point and restoring that copy.
One test runs the runner's whole plan this way, with the worker's own
commands run in the same process. Other tests redeliver a resume by the id of
the latest checkpoint, as a map keyed by the interrupt id, and to the earlier
checkpoint on which the case waited, and check the form and the addressing
that the record names and the list beside the gate. Nothing in these tests is
evidence of how PostgreSQL behaves.

## Run live

Run this from `assignment4/`. The coordinator runs it; Docker must be running.

```sh
python3 spikes/a2_approval_seam/pg_container.py start
export A2_SPIKE_DATABASE_URL=postgresql://postgres@127.0.0.1:55431/a4_m1_spike
uv run --locked --no-sync python spikes/a2_approval_seam/runner.py --out <scratch directory>/a2-result-<UTC time>.json
python3 spikes/a2_approval_seam/pg_container.py stop
```

`start` prints the export line once PostgreSQL answers; `--dry-run` prints
the Docker commands and runs nothing. The container runs the pinned image
`pgvector/pgvector:pg17@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd`
as `csci599-a4-m1-pg`, published on 127.0.0.1:55431 only (ADR 0031, item 5),
with trust authentication on that loopback port. It keeps no volume past
its life, so `stop` removes it and its data.

The runner takes the connection string from `--dsn` or from
`A2_SPIKE_DATABASE_URL`, never from a file. Prefer the environment variable:
an argument is visible in the process list. The workers receive the string
through their environment. It exits 0 only when every gate passed.

## What it records and where

One JSON file per run, at the path given with `--out`. The runner refuses a
path that already exists. Keep the file in the session scratch directory
until it is reviewed; it is evidence only once it is copied under
`planning/evidence/` and recorded. The file holds:

- `schema` (`a4-spike-a2/2`), the assumption, the run schema, and the
  environment: Python, the package versions, the psycopg implementation, the
  durability, the trial and crash plans, and the database server version,
  host and port.
- `thresholds_written_at`, which is before `measurement_started_at`, and
  `gates`, each with its threshold next to its measured value and `passed`.
  Two gates also carry `recorded`. Beside the redelivery gate: the seam
  tables it counts, LangGraph's tables it records, the LangGraph version, the
  resume form and the checkpoint addressing that the gate applies to
  (`gate_applies_to`), the row counts of `checkpoints`, `checkpoint_blobs` and
  `checkpoint_writes` before and after each redelivery next to the resume form
  it sent and the checkpoint it addressed (`checkpoint_table_rows`), the
  redeliveries after which LangGraph stored more than its one pending resume
  write, and the redeliveries in another form or addressed to another
  checkpoint than the gate's. Beside the forged-resume gate: how many forged
  resumes kept the interrupt id and how many saw a new interrupt replace it.
- `trials`: one log per trial, with every worker step (pid, exit code, the
  crash point where it was killed, its result), the traced node entries with
  their phase, the gate results, both request row digests, the counts, the
  read-back result and the redelivery record, which holds the resume form it
  sent, the checkpoint id it named, the latest checkpoint id read before it,
  the checkpoint it addressed, and the checkpoint table row counts before and
  after it.
- `pairs`: one log per barrier pair, with both gate results, their start and
  end in microseconds, and whether they overlapped. `overlapping_pairs`
  counts the pairs whose two submissions were in flight together.
- `forged`: one log per forged resume, with the resume value, the pending
  interrupt ids before and after it, the nodes it entered, the seam rows it
  wrote, the counts and the outcome of the real decision.
- `redelivery_behaviour` (what LangGraph did with the redelivered resumes,
  grouped by the resume form, the checkpoint addressed and the behaviour, with
  the rows each checkpoint table gained),
  `status`, `verdict` (`pass`, `fail`, or `incomplete` for a run that stopped
  early) and `finished_at`.

The runner rewrites the file after the trials and after the pairs, so an
interrupted run keeps what it measured. The file never holds the connection
string or a password; error text is redacted before it is stored.
