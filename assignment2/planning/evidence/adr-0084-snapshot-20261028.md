# ADR 0084: Fit the M8 Deploy to the M7 Container (J11, J1, J9) and Prove Durability by Redeploy

- Captured at (UTC): 2026-10-28T09:23:39.347382+00:00
- Status: agent decisions within the M8 scope the coordinator set in the resume brief.
  Decision 3 (J9) and decision 4 (no `src/` hook) follow the brief's "only if cheap" and
  "your call" and are open to the coordinator's correction.
- Relevant milestone: M8. Requirements DEP-03, DEP-04, DEP-05, DEP-12; checks T-SEC-02,
  T-DEP-01, T-LIVE-07.
- Sources: [resume brief](../prompts/2026-10-28T091407Z-m8-resume-brief.md); M7's M8
  inputs J1, J9, J11 in `planning/evidence/m7-completion-addendum-2-20261028.json`; the
  M7 deployment section (ADR 0051, ADR 0055 K7).

## Decision 1: J11, the upload passes `--ignore-file=.gcloudignore`

`gcloud builds submit` in `deploy.sh` passes `--ignore-file=.gcloudignore`, so M7's
allowlist protects the upload even where gcloudignore is turned off. A test asserts the
flag. The local upload check no longer requires `deploy/cloudbuild.yaml` in the upload:
gcloud reads `--config` locally, and M7's allowlist does not upload `deploy/`.

Checked locally (no cloud call) on 2026-10-28: `gcloud meta list-files-for-upload` over
a scratch tree holding M7's `.gcloudignore` and stand-ins for every path kept `Dockerfile`,
`.dockerignore`, `main.py`, `requirements.txt`, `src/`, `static/`, `chroma_index/` (the
database and a segment file), `data/generated/peps.sqlite`,
`data/generated/index_manifest.json`, and `data/corpus/manifest-v2.json`, and dropped
`.env`, `.env.local`, `.venv/`, `data/generated/cache/`, `data/corpus/manifest.json`, and
`deploy/`. The real index is checked the same way by `./deploy.sh --check` before the
build, and inside the image by M7's `verify_container.py`.

## Decision 2: J1, the SQLite files ship without free pages

- `deploy/compact_sqlite.py` (standard library only) runs `VACUUM INTO` on a copy of
  `chroma_index/chroma.sqlite3` and of `data/generated/peps.sqlite`. The copy replaces the
  file only if `PRAGMA integrity_check` is `ok`, it has no free pages, and every ordinary
  table holds the same rows with the same rowids (a digest of `SELECT rowid, *` in rowid
  order; `WITHOUT ROWID` tables sorted; virtual tables through their shadow tables).
  VACUUM may renumber the rowids of a table without an `INTEGER PRIMARY KEY`, so the rowid
  comparison is what makes the copy safe for Chroma. A file with a `-wal`, `-shm`, or
  `-journal` beside it is refused (the database is in use).
- A build (`./deploy.sh` without `--setup-only` or `--check`) runs it in the local
  preflight, before the upload, and then checks the result; `./deploy.sh --check` fails
  when either file has free pages. The index content checks (`src.rag.verify_index`, and
  M7's image checks) then run on the compacted files.
- M7 measured 7,002 free pages of 39,383 in `chroma.sqlite3`, so the image also shrinks.

## Decision 3: J9 (the SDK import on the first turn) waits for the coordinator

Importing the provider SDKs off the request path is a change in `src/` (the provider
module and the warm-up), which the M6 fixes were editing at the time. It costs 1.4 to
2.2 s on the first turn of each instance, does not fail a request, and with CPU allocated
outside requests (ADR 0083) a warm-up import would be cheap. Proposed to the coordinator
as a small `src/` change with a test before the refreeze; not made here.

## Decision 4: durability across instances is shown by a redeploy, with no `src/` hook

T-LIVE-07 runs in two phases: a turn, then `./deploy.sh --redeploy` (a new revision of the
same digest, so every instance is new), then the follow-up. The evidence is the follow-up
using the first turn's context, its `state_load` reading the Firestore checkpointer, the
history route returning the stored turns, and `/health` `started_at` later than the first
turn's end. Instance and revision IDs on `/health` (audit G32, G80, rated minor or nit)
and `source_commit` (G61, optional) are not added: no graded clause needs them, and
adding `src/` code would change the frozen build. `verify_live.py` reads them if a later
build adds them.

## Consequences

- A TA's one-command deploy compacts the generated files before uploading them; the
  compaction is logged and verified.
- The first turn on each new instance still waits for the SDK imports (J9) unless the
  coordinator asks for the change.
- T-LIVE-07's evidence of a new instance rests on the redeploy and `started_at`, not on an
  instance ID.
