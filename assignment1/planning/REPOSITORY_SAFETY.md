# Repository Safety and Agent-Assisted Development

Use agents to speed up scoped implementation, review, tests, and deployment work
while retaining evidence that another person can inspect and reproduce. The owner
still reviews the work, verifies academic claims, and writes the final personal
narrative. Automation does not by itself establish correctness or full rubric credit.

## Repeatable work unit

1. Read local instructions, milestone state, and relevant requirement IDs. Define
   the acceptance criteria and keep the change within the authorized milestone.
2. Delegate independent work when useful, with explicit file ownership. Keep the
   integration review with one agent; never overwrite another worker's changes.
3. Inspect the combined diff. Run the relevant assignment-local checks using
   `workflow.py run` so timing, exit status, source hashes, and Git metadata are
   recorded. Review failures and repair the cause before declaring success.
4. Create a concise English evidence snapshot for material decisions and results.
   Reference it in an append-only event. Retain failed evidence and add corrections.
5. Stage intended files, inspect the staged diff, run the foundation check again,
   and scan the staged contents. Commit a small coherent change, scan history,
   push with the existing SSH remote, and inspect CI for that exact commit.
6. Mark a milestone complete only after its acceptance criteria pass. Do not start
   cloud deployment, billing changes, or external publication just because a plan
   describes them. Record actual deployment evidence when that work is authorized.

Run from this directory:

```sh
python3 scripts/workflow.py check
python3 scripts/workflow.py run --label foundation-tests -- python3 -m unittest discover -s tests -v
git diff --check
git diff --cached --stat
gitleaks git . --pre-commit --staged --redact=100 --no-banner
gitleaks git . --redact=100 --no-banner --log-opts=--all
```

The Git commands require a checkout; the Python workflow also works in a standalone
copy. Git must be installed for tests that exercise the real ignore matcher. Use
Gitleaks 8.30.1 for parity with this audit and CI; install an official release and
verify its published SHA-256 checksum. Scanner findings need review, not automatic
suppression. Do not paste matched values into issues, chat, or evidence.

## File boundaries

| Content | Git and submission | Docker / Cloud upload |
| --- | --- | --- |
| Source, tests, instructions, dependency locks | Retain | Source and locks retained; tests omitted |
| Reviewed planning records and process log | Retain essential English evidence | Planning directory omitted; process log retained |
| `.env.example` with placeholders | Retain | Omitted from Docker; allowed in Cloud upload |
| Real `.env`, `.envrc`, keys, ADC, service-account files | Exclude | Exclude |
| Cloud/SSH state and private agent authentication/history | Exclude | Exclude |
| Virtual environments, IDE state, caches, generated build output | Exclude | Exclude |
| Raw logs, raw traces, `.private/`, `.local/`, `.artifacts/` | Exclude | Exclude |
| Curated SQLite database data | Retain if required and reviewed | Retain if needed at runtime |
| SQLite journal, WAL and SHM sidecars | Exclude | Exclude |

The root and assignment `.gitignore` policies are intentionally mirrored. The
assignment retains its own complete rules. `.gcloudignore` is independent, and
`.dockerignore` uses explicit recursive matching. Submission packaging is a future
release step: it must apply its own inspected file allowlist and never ZIP the whole
working directory indiscriminately. Git ignore rules alone do not protect archives.

Ignore patterns are a guardrail, not a classification system. A credential with an
unexpected filename can bypass them; a force-added file can already be tracked.
The foundation checker therefore inspects indexed blobs and rejects ignored paths
in the index. Gitleaks scans recognized secret formats across reachable history.
Neither mechanism proves the absence of every secret. Review new data and config.

## CI and evidence boundary

The foundation workflow uses read-only repository permissions, immutable action
revisions, a checksum-pinned scanner, and no persisted checkout credential. It runs
history scanning, tracked-ignore checks, foundation tests, and an isolated assignment
copy. It receives no application API or cloud credentials and does not deploy.

Evidence is exported only after foundation, index, JSON, and ledger validation;
the export is scanned again before upload. Unsafe evidence causes refusal rather
than a raw-directory upload. Actions console output is a separate surface: the
workflow utility does not capture or redact arbitrary command output. Do not run
commands that print credentials. Artifact retention is 90 days, so preserve essential
reviewed evidence inside the assignment for the final submission.

## Observed repository constraints

At the configuration audit, the repository was private, the owner had admin access,
and `main` tracked `origin/main` over the existing SSH identity. GitHub Actions was
enabled. The repository-wide Actions policy allowed all actions and did not mandate
SHA pinning; this workflow pins its own action revisions explicitly.

The branch-protection API returned HTTP 403 with an account-plan restriction for
this private repository. CI checks therefore run but are not enforced as a protected
branch requirement. Keep the repository private. Use the reviewed staged diff,
local checks, and exact-commit CI result as the current operational gate. No account
upgrade, visibility change, or repository-wide policy change was made by this audit.

Docker's engine was unavailable locally during the audit. Recursive patterns were
reviewed, but a real image build remains a later milestone gate. Native GCloud
upload-file listing was tested without uploading or deploying anything. The current
foundation text checker is not yet a binary-data validator; adapt it with explicit
safe binary handling before introducing the planned SQLite dataset.

## References

- [Git ignore semantics](https://git-scm.com/docs/gitignore)
- [Docker build context and ignore rules](https://docs.docker.com/build/concepts/context/#dockerignore-files)
- [GCloud ignore semantics](https://docs.cloud.google.com/sdk/gcloud/reference/topic/gcloudignore)
- [Gitleaks releases and usage](https://github.com/gitleaks/gitleaks)
