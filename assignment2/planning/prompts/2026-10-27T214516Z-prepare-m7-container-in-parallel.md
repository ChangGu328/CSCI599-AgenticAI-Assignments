# Owner Decision: Prepare M7's Container in Parallel with M6

- Captured at (UTC): 2026-10-27T21:45:16.619833+00:00
- Source: project owner, as an answer to structured questions in the coordinating
  Claude Code session at 2026-10-27T21:37:53Z (time as reported by the
  coordinator), relayed to this M7 session in its start brief. This session did not
  see the original exchange.
- Capture mode: the coordinator's English translation of the selected option. The
  Chinese original is not copied into the repository. The other choices made in the
  same answer are listed as the coordinator summarized them, not as option text.
  The execution conditions below paraphrase the coordinator's brief; they are not
  the owner's words.
- Relevant milestone: M7 (prepared early), with M6 still in progress in its own
  session. Requirements DEP-03, DEP-10, UI-08, SEC-01; checks T-CON-01, T-CON-02,
  T-SEC-02 (image part).
- Authority: explicit owner decision (permission to prepare M7 on its own branch
  while M6 is unfinished). It does not authorize any push, PR, merge, paid call, or
  cloud action.
- Working branch: `a2/m7-container`, created from `origin/main` at
  `d528e580a025375361fb88a87ec05608037ddb22` with no upstream.

## Selected option (coordinator's translation)

"Prepare M7's container early: on branch a2/m7-container, write the Dockerfile,
.dockerignore, .gcloudignore and the container checks. After M6 merges, rebuild and
re-verify on the final code. Risk: if M6 changes dependencies or how the app starts,
this needs rework."

## Other choices in the same answer (coordinator's summary)

- Split the M5 page fixes into their own M6 session.
- Pre-author and seal the held-out suites.
- Have the coordinator run a rubric gap audit.
- "Do it now" for the D8 Cloud Run SSE pre-check and GCP preparation. The D8 option
  said this also reconfirms D6 (Secret Manager) and D11 (`us-west2`). The
  coordinator runs those cloud steps itself and will hand this session sanitized
  records to commit on this branch.

## Execution conditions (paraphrase of the coordinator's brief)

- Clean-room inputs: the handout (Section 4 on Cloud Run), the instructor's
  reference docs, the `assignment2/` tree at `d528e58`, and the official docs of
  the pinned versions, Docker, and Cloud Run. No other branch, worktree, or PR is
  read. Once the coordinator says M6 has merged, `origin/main` is merged into this
  branch.
- Deliverables: a multi-stage `python:3.13-slim` `Dockerfile` with a non-root user
  and `uvicorn main:app` on `0.0.0.0:$PORT`, dependencies from the hashed
  `requirements.txt` (checked against `uv.lock`), the generated index and metadata
  database inside the image (not rebuilt), and no `.env`, keys, `node_modules`, or
  unneeded tests; `.dockerignore`; `.gcloudignore`; container checks in a new
  script with tests; a deployment section in the docs.
- ADR 0039 inputs: `COPY --chown` the index so the runtime user can write it (the
  read-only copy stays a fallback; on Cloud Run `/tmp` is memory and the copy costs
  about 254 MiB); start uvicorn with a graceful-shutdown timeout below Cloud Run's
  SIGTERM grace period.
- Assignment 1 lessons: the container must start and `/health` must answer 200
  (degraded) with no keys, with a read-only root filesystem (tmpfs `/tmp`) including
  a read-only index, and with Tavily unreachable; each case is tested and recorded.
- Measure for M8: image size, memory at idle and during a turn, and cold start to
  `/health`.
- Exit checks T-CON-01, T-CON-02, and T-SEC-02 (image part, including Gitleaks on
  an exported image filesystem) are provisional until M6 merges; after the merge
  they are rerun on the merged code, and that rerun is the gate.
- Any run that would call paid providers stops first with the plan, call counts,
  estimated USD (`src/llm/pricing.py`), and a cap, and waits for the owner. No
  registry push, Cloud Build, or other cloud action (M8). No change to `src/`
  behavior without proposing it to the coordinator first. No push, PR, comment, or
  merge. `MILESTONES.md`, `TEST_PLAN.md`, and `REQUIREMENTS.md` are not edited
  without the coordinator's OK.
- ADR numbers: M7 uses 0050 to 0059 (M6 uses 0040 to 0047; its page-fix sibling
  0048 to 0049).

## Effect

- ADR 0050 records the plan change: M7 is prepared in parallel, and its exit gate
  runs only after M6 merges, on the merged code.
- M7 is recorded as `in_progress`. Container work follows these records.
- This branch does not record the PR #30 (M5) merge outcome: M6, which started
  first from the same `main`, is the next work unit for that merge.
