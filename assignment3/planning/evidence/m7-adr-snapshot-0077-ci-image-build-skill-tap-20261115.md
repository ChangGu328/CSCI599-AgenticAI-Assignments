# ADR 0077: The CI Image Build Gets the Public Skill Tap (Root Change on Its Own Branch)

- Captured at (UTC): 2026-11-15T18:22:19Z (clock).
- Status: accepted. Agent proposal adopted under the owner's general
  pre-approval of all operations and adoption of the agent's recommendations
  (`planning/prompts/2026-11-15T085814Z-owner-window-first-and-no-rerun.md`;
  `planning/prompts/2026-11-15T181721Z-owner-keep-window-and-finish-remaining-work.md`,
  interpretation point 5). The owner did not name this change explicitly.
- Relevant milestone: M7.
- Source: CI runs 43702493043 (push) and 43702496142 (pull_request) on
  5caae39.
- Decision ID: ADR-0077. Adds to ADR 0076 point 6; changes no pass criterion.

## Context

On 5caae39 the offline job passed every test step (2990 passed, 12 skipped;
the standalone copy checks passed) and failed in its last step, the image
build: `install-skill.sh` stopped with "the tap (owner/repository) is
required" (exit 2), because the workflow ran `docker build` without the
`SKILL_TAP` build argument that `deploy/cloudbuild.yaml` passes. The step is
skipped while main has no Dockerfile, so the M7 Dockerfile met it for the
first time on PR 58 (the earlier run on 9f12538 stopped at the test step).
The workflow is a root-level file; `../AGENTS.md` allows a root change only on
its own branch with the owner's approval.

## Decision

1. The workflow reads the tap from the tracked publication record
   `planning/evidence/m3-skill-publication-20261111.json`, as
   `deploy/deploy.sh` does, and passes it as `SKILL_TAP`; no account name is
   written in the workflow. The job time limit goes from 30 to 45 minutes,
   because the full image build now runs after the test steps (the failed run
   reached the image step after about 20 minutes).
2. The change lives on branch `a3/ci-image-skill-tap` (commit 6c37f41, PR
   59). It is checked by a `workflow_dispatch` run on that branch (run
   43746259324; the image step is skipped there because main has no
   Dockerfile) and merged into main after it passes. The branch is also
   merged into `a3/m7-deploy`, so the next run on PR 58 builds the image with
   the tap; once PR 59 is in main, PR 58's diff holds only `assignment3/`
   changes.
3. No image input changes. The deployed image (built from ea440a9) and the
   window are untouched; the CI image is a check only and its digest is not
   compared with the deployed one.

## Alternatives

- A repository variable with the tap: not chosen; a settings change and a
  second source of truth.
- Building only up to the stage before the skill install: not chosen; it
  skips half of the final stage.
- Letting `install-skill.sh` or the Dockerfile accept an empty tap in CI: not
  chosen; both enter the image, and the frozen build must stay as deployed.

## Consequences

- Grading risk: none for the deployed build; the M7 CI evidence gains a full
  image build from the repository.
- Technical risk: the CI build downloads the public skill from GitHub, so a
  GitHub outage or rate limit fails the step for a reason outside the code (a
  rerun settles it). A 45-minute limit leaves room for a slow runner.
- Cost: CI minutes only.
