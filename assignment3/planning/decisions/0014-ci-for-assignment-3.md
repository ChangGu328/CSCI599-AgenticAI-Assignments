# ADR 0014: CI Is Enabled for Assignment 3

- Captured at (UTC): 2026-11-11T10:03:05.767700+00:00
- Status: accepted by explicit owner instruction ("CI: I adopt your suggestion and
  enable it"). The workflow's contents are the coordinator's suggestion that the
  owner adopted.
- Relevant milestone: M0; applies to every Assignment 3 PR once the workflow is on
  main.
- Source: [question about CI](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md),
  [CI enabled](../prompts/2026-11-11T100302Z-enable-ci-deadline-oauth-impact.md).
- Decision ID: D13.

## Context

Assignment 2 had no CI by owner decision, and each merge needed a full set of
local runs on the exact PR head. The owner said those runs took too long and
asked whether CI was advisable.

## Decision

- A path-filtered GitHub Actions workflow runs the offline checks for Assignment
  3: ruff, mypy, unit and integration tests with fake upstreams, the traceability
  test, the ASCII check, `python3 scripts/workflow.py check --no-record` (the
  non-writing form), Gitleaks, a
  standalone exported copy, and a container build once a Dockerfile exists.
- The workflow holds no real secrets and makes no call to a paid provider, the
  laptop, or a deployed instance.
- A PR merges only when that workflow has passed on the exact PR head commit. A
  new commit needs a new run.
- Live checks (Ollama, Tailscale, the real cloud model, Google, Telegram, the
  deployed instance) stay local and run only in their milestones.
- The workflow file lives under the root `.github/` directory, so it is a root
  change with its own branch and PR, separate from Assignment 3 branches.
- Until the workflow is on main, the same offline checks run locally on the exact
  head and the PR says so.

## Alternatives

- Local exact-head checks as in Assignment 2: rejected by the owner for the time
  they cost.
- CI that also runs live checks: rejected; it would need real secrets in the
  hosted environment and paid or private endpoints.

## Consequences

- Grading risk: none directly; CI earns no points. It lowers the chance of
  merging a broken head under time pressure. Workflow logs expire, so essential
  release evidence is still kept inside the assignment.
- Technical risk: a path filter that misses a file lets a change merge unchecked;
  the filter covers all of `assignment3/` and the workflow file itself. Gitleaks
  in CI must use the assignment's configuration and the agreed digest format, or
  it will fail on false positives. The existing Assignment 1 workflow may also
  trigger on root changes and has been red before; the root PR may need an owner
  decision.
- The root `AGENTS.md` bullet for Assignment 3 must state this rule so that root
  and assignment instructions agree.

## Amendments

- 2026-11-11T10:34:15Z, M0 review, before any ledger event referenced this record: the record referred to a CI-safe form of `workflow.py check` that did not exist.
  `check --no-record` was added to `scripts/workflow.py` with a test; it prints
  the same report and returns the same exit code without writing an event or an
  evidence file. Plain `check` stays for working branches. The root `AGENTS.md`
  update named in Consequences is tracked as an M0 owner gate in
  `../MILESTONES.md`.
