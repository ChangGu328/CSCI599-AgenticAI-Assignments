# Owner Decisions: M8 Setup Batch A, Service Settings, Live-Run Budget, Fresh-Project Proof

- Captured at (UTC): 2026-10-28T05:45:32.139Z, from the owner's answers in the
  coordinating session.
- Source: the project owner, answering four questions directly in the coordinating
  session. The questions were based on the M8 session's notes
  `m8-secrets-and-cloud-action-batch-20261028.md` and
  `m8-owner-decision-note-20261028.md`, and on the coordinator's dry-run listing of
  `./deploy.sh --setup-only --dry-run --project csci599-agenticai-510708` at M8 head
  4274fdc.
- Capture mode: the owner chose options written in Chinese. This is a reviewed English
  rendering of the questions and the chosen options.
- Relevant milestone: M8.

## Before the questions

The coordinator read `deploy/create_secrets.sh` in full and told the owner the
following:
- The script never prints, logs, or passes a key value as a command-line argument.
  Values reach gcloud through `printf '%s'` on stdin.
- The owner runs it personally, in their own terminal:
  `deploy/create_secrets.sh --project csci599-agenticai-510708 --from-env-file
  <the owner's assignment2/.env>`, from the M8 worktree.
- No agent runs it.

## Question 1: run Batch A (`./deploy.sh --setup-only`)?

The question listed the actions:
- enable `cloudresourcemanager` (the other APIs are already on);
- label the `csci599-a2` repository;
- create the build staging bucket;
- create the runtime and build service accounts;
- grant project-level `datastore.user` (runtime) and `logging.logWriter` (build);
- grant the repository writer and bucket viewer roles (build);
- grant the four secret accessor bindings (runtime);
- grant `serviceAccountUser` for the owner on both accounts.

No Assignment 1 resource is touched. The batch runs only after the secrets exist and
stops if any is missing.

Selected: "Approve". The option said:
- the actions are idempotent and create only A2 resources;
- the only project-level changes are the two role grants to the new accounts;
- the stated risk is that the project is shared with A1, but A1 does not use
  Firestore.

Not selected: "Ask me for each command".

## Question 2: Cloud Run service settings

Selected: "Use these recommendations":
- 2 GiB memory;
- instance-based CPU (`--no-cpu-throttling`) with startup CPU boost;
- minimum 0 instances during acceptance, so the cold-start checks are real;
- gen2;
- 300 s request timeout;
- the public endpoint limited to 120 turns per hour per client address;
- USD 5 per day per instance (at most USD 15 with three instances).

The option said that, with scale-to-zero, cost is a few cents to a few dollars a day,
mostly inside the free tier. Whether to keep one warm instance through grading
(about USD 2 per day) is asked after acceptance.

Not selected: "The handout defaults" (1 GiB, request-based CPU).

## Question 3: pre-approve the M8 live paid runs

Caps per run:

| Run | Cap (USD) |
| --- | ---: |
| smoke | 0.30 |
| full, including ten concurrent streams | 2.50 |
| durable memory | 0.15 |
| cold start, three samples | 0.75 |
| live held-out suite B | 1.60 |

The total cap is about USD 5.30, with about 40 to 60 Tavily calls. M7's already
approved container run (USD 0.60) is separate.

Selected: "Pre-approve, total cap USD 5.30". The option said:
- the runs follow one another directly after the deploy;
- the run stops before any turn that could cross a cap;
- the run stops and reports on any failure;
- suite B runs once, and its result is recorded unchanged.

Not selected: "Ask me after the deploy".

## Question 4: fresh-project deploy proof (audit G28/G50/G57)

Selected: "B: use the current shared project and state the limits plainly". The
option said:
- every A2 resource is new;
- the deploy log records whether each step created a resource or found it existing;
- the APIs and Firestore already exist, so those steps prove only that re-running
  them is safe;
- this is the fastest option.

Not selected: "A: a throwaway new project". That needs a billing link and about one
more hour.

## Why this record is outside the repository

The coordinator does not commit. The M8 work unit commits this record unchanged
before acting on it.
