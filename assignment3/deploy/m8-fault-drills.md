# M8 fault drills on the deployed instance (T-REL-01)

Status: prepared, not run. Nothing in this file has been run against the
instance. The tool is `scripts/m8_fault_drills.py`; its offline tests
(`tests/test_m8_fault_drills_script.py`) use test doubles only.

## The 48-hour window runs: do not run these drills now

The 48-hour window has run since 2026-11-15T09:20:57Z (relayed by the
coordinating session). Every cell of this file stops or starts the instance,
changes a secret version, an IAM binding or a snapshot object, or breaks a
dependency of the running agent, and any of that voids the window (`AGENTS.md`;
TEST_PLAN Section 13). Whether, when and how the drills run now is ADR 0081
Q20 (options: not run and disclosed; run after the window and before
submission; void the window). Until the owner answers, this file is a
procedure only: `plan` and DRY_RUN only. The tool refuses a live cell, and the
F08 consumer, unless `--outside-window` is given, which states that the window
has ended or that the owner chose to void it.

T-REL-01 asks for one drill per cell of the fault matrix of TEST_PLAN Section 12:
11 dependency failures (F01 to F11) by 4 phases (B boot, R request, C cron job,
S shutdown), 44 cells, each with a recorded UTC time, an injection, an
observation and a restore step. Every cell must meet the common pass criterion
of Section 12:

1. the web page and `/health` answer with HTTP 200 during the failure;
2. a cloud-routable chat request completes in under 60 s (for F03, F04 and F06
   through the documented fallback);
3. the failure is visible in `/health` and in exactly 1 structured log line per
   detection, with the dependency named;
4. 0 restart loops (at most 1 process restart caused by the drill);
5. after the restore step, `/health` shows the dependency healthy within 120 s
   with 0 redeploys.

The tool checks parts 1 to 5 automatically where it can and asks the operator
the phase's expected behaviour (the text of the Section 12 cell). A cell with a
failed automatic check or a "no" from the operator fails; a cell without an
operator answer stays "needs_review"; only a cell where every part passed is
"pass".

## Preconditions (all of them, before the first live cell)

1. M7 has reported its own deployed checks finished. The interfaces this tool
   targets are the M7 design as relayed (ADR 0070, not merged when this was
   written): `/health` with the dependency fields `local_model`, `tailscale`,
   `cloud_signin`, `cloud_model`, `cloud_fallback`, `google`, `telegram`,
   `bucket`, `snapshot` and `secrets`; `POST /v1/chat/completions` with the API
   server key; `POST /operator/run-now` with the operator key; JSON log lines
   with `kind` and `bootId`; secrets named `csci599-a3-*`; the runtime identity
   `csci599-a3-runtime`. Compare them with ADR 0070 first; a difference is fixed
   in the tool (with its tests) before a live run.
2. The owner has given the M8 go-ahead after the cost report (ADR 0081 Q1) and
   has approved the destructive drills as a block (ADR 0081 Q8).
3. The clauses that ADR 0035 carries to "before the M8 evidence run" are
   closed or re-decided (judging record
   `planning/evidence/m8-carried-clauses-judging-20261115.json`).
4. The prerequisites the tool lists per drill are confirmed against ADR 0070
   (`python3 scripts/m8_fault_drills.py list`). On main 550e949 the routing
   proxy has no second cloud model (NVIDIA NIM fallback, ADR 0034 item D2) and
   no 404 fault switch, so F03, F04 and F06 cannot pass until those exist; F05
   needs a way to turn the mocked-429 switch on and off on the instance without
   a redeploy. A live run of such a drill is refused until
   `--prerequisites-confirmed` is passed.
5. The restart-cadence switch (`control/restart-cadence.json` in the state
   bucket) is paused, so no planned restart falls inside a drill.
6. No other session runs a live check on the instance. Before each drill, write
   a lock note `m8-live-lock.md` in the shared notes folder of the session
   group with the drill, the operator and the UTC start; remove it after the
   restore. A destructive drill never overlaps another session's live check.
7. The laptop is on, Ollama runs the configured tag and Tailscale is up, so the
   baseline is healthy (the tool records the baseline and marks a cell
   "needs_review" when it was not).

## Environment (values are never printed)

Run from the `assignment3/` directory, in the shell of the person who runs the
drills:

```sh
export M8_PROJECT="<project id>"
export M8_BUCKET="<state bucket name>"
export M8_BASE_URL="$(gcloud beta run instances describe csci599-a3 --region us-west2 --quiet --format='value(status.urls[0])')"
read -rs M8_API_KEY && export M8_API_KEY
read -rs M8_OPERATOR_KEY && export M8_OPERATOR_KEY
```

`read -rs` takes the key from the keyboard without echo; the key is never an
argument, never in the shell history and never written by the tool (every
record passes through a redaction of both keys). `DRY_RUN=1` in the
environment blocks every live run.

## Commands

```sh
python3 scripts/m8_fault_drills.py list
python3 scripts/m8_fault_drills.py plan --cell F09-R
python3 scripts/m8_fault_drills.py plan --drill F09
python3 scripts/m8_fault_drills.py run --drill F09 --live --confirm F09 --outside-window
python3 scripts/m8_fault_drills.py run --cell F11-B --secret csci599-a3-api-server-key --live --confirm F11-B --outside-window
```

`plan`, and `run` without `--live`, print the plan of the cell (every command
it would run, every owner step, the waits) and run nothing; two calls print the
same text. `run --drill Fxx` runs the four cells in the order B, R, C, S, each
with its own injection and restore. Options: `--allow-laptop-commands` lets
the tool quit and start Ollama and run `tailscale down` and `up` on the laptop
itself (ADR 0081 Q3, NEW-I); without it those steps are owner steps.
`--no-input` runs without an operator (owner steps are skipped and the cell
stays "needs_review"). Results go to `.artifacts/m8/drills/<UTC>-<target>.jsonl`
(Git ignores `.artifacts/`).

## Order of the drills

Reversible drills first, then the drills that change a secret or a binding,
and F07 last, because its restore is the Google renewal (ADR 0081 Q10).

| Order | Drill | Injection, by whom | Restore, by whom | Planned restarts per drill |
| ---: | --- | --- | --- | ---: |
| 1 | F01 laptop off or Ollama stopped | quit Ollama: laptop command or owner | start Ollama | 2 (B start, S stop and start) |
| 2 | F05 cloud 429 | mocked-429 switch on: owner (ADR 0070 command) | switch off | 2 |
| 3 | F04 cloud 404 | 404 fault switch on: owner (ADR 0070 command) | switch off | 2 |
| 4 | F10 corrupt or incomplete snapshot | agent uploads two crafted snapshot objects | agent deletes them | 2 |
| 5 | F08 Telegram conflict | owner runs the second consumer (below) | owner confirms it exited | 2 |
| 6 | F06 NIM unavailable | agent disables the newest NIM key version | agent enables it | 2 |
| 7 | F11 missing secret, per secret | agent disables the newest version | agent enables it | 2 per secret |
| 8 | F09 bucket unavailable | agent removes the runtime identity's bucket role | agent grants it again | 2 |
| 9 | F02 Tailscale | B: owner adds a synthetic invalid key version; R, C, S: `tailscale down` on the laptop | B: owner adds the good key again; R, C, S: `tailscale up` | 3 |
| 10 | F03 ChatGPT sign-in | owner puts the invalid test copy in place (ADR 0070 method), loaded at a boot | owner puts the good state back, or signs in again | up to 8 |
| 11 | F07 Google `invalid_grant` | owner revokes the assistant's access in the test account | owner authorizes again and adds the new token version | 2 |

Notes:

- F11 runs once per runtime secret in each phase (ADR 0081 Q8 proposes the
  full scope: 9 secrets by 4 phases). The live list of names comes from
  `gcloud secrets list --filter=name:csci599-a3- --format='value(name)'`
  (names only). With the API server key disabled the expected behaviour is
  "chat is unavailable": `/health` reports `chat.available` false and a chat
  request gets 503; the tool judges that cell on it.
- Secret Manager's `latest` alias does not fall back to an older version, so a
  version that holds a synthetic invalid value (F02 boot, F03) is restored by
  the owner adding the good value again as a newer version, with the value
  piped and never shown, then disabling the invalid version. A disabled
  version (F06, F11) is restored by enabling the same version again.
- F09: IAM changes can take minutes to take effect. The tool waits 120 s for
  the detection; if the restore is not visible within the 120 s of criterion 5,
  the cell fails and is reported as such; the time the healthy state appears
  is in the `dependency_state` log line.
- F10 uploads, under the state prefix, a snapshot with a `begin.json` and no
  manifest and a newer one whose manifest has a wrong self-checksum. Both ids
  are one day ahead of the clock, so they are the newest. The restore of the
  state sync must skip both and restore the newest complete snapshot, and say
  which. The objects are uploaded create-only and deleted in the restore step.
  `tests/test_m8_fault_drills_script.py` checks that the repository's own
  `parse_manifest` rejects the crafted manifest with `checksum_mismatch`.
- F08: the owner exports the production bot token in a second terminal without
  printing it and runs
  `python3 scripts/m8_fault_drills.py telegram-conflict --seconds 120 --live --confirm telegram-conflict --outside-window`.
  The consumer long-polls `getUpdates` without an offset, so it confirms no
  update and no message is lost; it makes at most 60 requests and prints only
  status counts.
- F03: confirm first that a good copy of the sign-in state is in the bucket.
  The refresh token is single-use; a failed restore needs a new owner sign-in on
  the instance.
- A boot drill restarts the instance with the failure present; a shutdown drill
  stops it with the failure present, then the restore runs and the instance is
  started again. Criterion 4 allows the planned restarts of the cell plus one.

## Restore failure

If a restore does not bring the dependency back: stop the drill sequence,
record the cell as failed with its UTC times, and tell the owner. Never start
the next drill while a dependency is still broken. Never fix it by redeploying
without the owner's decision.

## Evidence

The raw result files stay in `.artifacts/m8/drills/`. After the run, one new
evidence file in `planning/evidence/` lists every cell with its verdict, its UTC
start, injection, restore and end, the automatic criteria, the operator answer,
and the SHA-256 of each raw result file (a list of objects with `path` and
`sha256`). Failed cells are kept unchanged; a rerun after a fix is a new run
with a new file. The file is linked from a `workflow.py record --kind
verification` event.

## What the tool never does

- Print, store or pass as an argument the API server key, the operator key or
  the bot token.
- Read or add a secret value: agent commands only disable or enable versions;
  every step that enters a value is an owner step.
- Redeploy, change the instance configuration, or touch a resource of another
  assignment.
- Run anything live without `--live --confirm <target>`, or while `DRY_RUN=1`.
- Wait inside a loop: a cell has at most three fixed pauses (detection, the
  job run of the C phase, the restore), and the four cells of a drill are four
  separate calls.
