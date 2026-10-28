# Owner Approval: The Live Spoof-Probe Revision (ADR 0085, Decision 3)

- Captured at (UTC): the question was asked at 2026-10-28T10:32:07.435Z and answered at
  2026-10-28T10:32:27.692Z, in the coordinating session.
- Source: the project owner, answering directly in the coordinating session.
- Capture mode: the owner selected an option written in English. This record repeats
  the question and the selected option.
- Relevant milestone: M8 (ADR 0045 live probe; ADR 0090 B11).
- Basis: M8's ADR 0085 decision 3 on `a2/m8-cloud-run`, which states that the probe
  revision is a cloud action outside the approved batches and waits for the owner.

## Question

"M8 wants to run one live check of the rate limiter behind Cloud Run's front end. It
would temporarily redeploy with the limit set to 2 turns per hour, send a few
greetings with forged client-address headers, then redeploy back to 120. Run it?"

## Selected option

"Run it (Recommended)". The option said:
- it costs about USD 0.02, takes about 5 minutes, and runs after suite B;
- it proves the limit follows each grader's real address;
- the risk if untested: if the limiter keys on a shared front-end address, every
  visitor shares one 120-turns-per-hour bucket, and graders could get refused;
- for a few minutes the public URL allows only 2 turns per hour. Grading has not
  started, and M8 confirms the restore.

Not selected: "Skip it". That option said it was faster and made no cloud change; the
local tests already cover the limiter's address rule; and the live behavior behind
Google's front end would stay unverified and be disclosed as not run.

## Conditions the coordinator attaches

- It runs only after suite B's single run is complete and recorded, and never during
  it.
- The steps:
  1. `RATE_LIMIT_TURNS_PER_HOUR=2 ./deploy.sh --redeploy --yes`;
  2. `verify_live.py --checks spoof`;
  3. `./deploy.sh --redeploy --yes`, which restores the approved 120 turns per hour.
- Each step is recorded value-free.
- After the restore, /health must report 120 turns per hour before M8 reports done.
- If the restore fails, M8 stops and reports at once.
- The spend counts against the non-suite-B live caps already approved at
  2026-10-28T05:45:32Z.

## Why this record is outside the repository

The coordinator does not commit. M8 commits this record unchanged before it acts on
it.
