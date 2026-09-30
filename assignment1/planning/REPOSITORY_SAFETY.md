# Repository Safety and Agent-Assisted Development

Use agents to speed up scoped implementation, review, tests, and deployment work
while retaining evidence that another person can inspect and reproduce. The owner
still reviews the work, verifies academic claims, and writes the final personal
narrative. Automation does not by itself establish correctness or full rubric credit.

## Repeatable work unit

1. Read local instructions, milestone state, and relevant requirement IDs. Define
   the acceptance criteria and keep the change within the authorized milestone.
   Before each new stage or distinct requirement, fetch and create a new named
   non-main branch from current `origin/main` (or a documented required dependency
   branch). Verify the active branch before any edits, including prompt capture.
2. Delegate independent work when useful, with explicit file ownership. Keep the
   integration review with one agent; never overwrite another worker's changes.
3. Inspect the combined diff. Run the relevant assignment-local checks using
   `workflow.py run` so timing, exit status, source hashes, and Git metadata are
   recorded. Review failures and repair the cause before declaring success.
4. Create a concise English evidence snapshot for material decisions and results.
   Reference it in an append-only event. Retain failed evidence and add corrections.
5. Stage intended files, inspect the staged diff, run the foundation check again,
   and scan the staged contents. Commit a small coherent change, scan history,
   push only the explicit working branch through the existing SSH remote, and
   open a pull request. Inspect CI for the exact current PR head before using
   GitHub's PR merge operation to update main. Verify the merge result and refresh
   local main only by fetching and fast-forwarding from `origin/main`.
6. Mark a milestone complete only after its acceptance criteria pass. Do not start
   cloud deployment, billing changes, or external publication just because a plan
   describes them. Record actual deployment evidence when that work is authorized.

Never push to remote `refs/heads/main`, including through `HEAD:main`, an implicit
push target, `--all`, `--mirror`, or a local merge followed by a push. All source,
configuration, documentation, prompt/decision records, and evidence changes follow
the same branch and PR policy. Continuing the same task can reuse its active branch;
new stages and distinct requirements cannot. Record branch/base revision, PR URL,
and checked commit in assignment-local evidence. Preserve the merge outcome in the
PR and CI artifacts, linking it in the next work unit's evidence when needed.
Post-merge documentation updates need another
branch/PR; they never justify a direct main push. See the complete self-contained
policy in [AGENTS.md](../AGENTS.md).

Run from this directory:

```sh
python3 scripts/workflow.py check
python3 scripts/workflow.py run --label regression-tests -- uv run --frozen pytest -q
git diff --check
git diff --cached --stat
gitleaks git . --config .gitleaks.toml --pre-commit --staged --redact=100 --no-banner
gitleaks git . --config .gitleaks.toml --redact=100 --no-banner --log-opts=--all
```

The Git commands require a checkout; the Python workflow also works in a standalone
copy. Git must be installed for tests that exercise the real ignore matcher. Use
Gitleaks 8.30.1 for parity with this audit and CI; install an official release and
verify its published SHA-256 checksum. Scanner findings need review, not automatic
suppression. Do not paste matched values into issues, chat, or evidence.

The assignment-local `.gitleaks.toml` preserves the default rules and handles
reviewed public-evidence checksum false positives using exact digests, fields, and
permitted report paths together. M2 and M3 source checksum reviews extend the same
narrow policy; no arbitrary digest or evidence-directory exemption is allowed. See [the decision](evidence/local-first-scanner-decision-20260925.json).
Pass this configuration explicitly for history, staged, and exported-evidence scans;
CI uses `--config assignment1/.gitleaks.toml` from the semester root. Other values in
the same report and the same value in another file must still be detected. Never
expand this exception to arbitrary hashes, evidence directories, or credentials.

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
| Reviewed public Markdown notes | Retain | Retain read-only runtime notes |
| Weather responses, MCP caches, and raw remote output | Exclude | Do not persist or include |
| Generic SQLite journal, WAL and SHM sidecars | Exclude | Exclude |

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
local checks, and exact-commit CI result as the current operational gate. The
mandatory branch/PR workflow applies despite this limitation: missing protection
does not authorize direct pushes to main. No account
upgrade, visibility change, or repository-wide policy change was made by this audit.

Docker's engine was unavailable locally during the audit. Recursive patterns were
reviewed, but a real image build remains a later milestone gate. Native GCloud
upload-file listing was tested without uploading or deploying anything. The current
foundation text checker is not a general binary-data validator. M3 tracks only
reviewed Markdown notes for Filesystem; Open-Meteo responses and MCP caches remain
untracked runtime data. The external weather server is installed from the exact
lockfile and is not copied into the repository as original source.

## References

- [Git ignore semantics](https://git-scm.com/docs/gitignore)
- [Docker build context and ignore rules](https://docs.docker.com/build/concepts/context/#dockerignore-files)
- [GCloud ignore semantics](https://docs.cloud.google.com/sdk/gcloud/reference/topic/gcloudignore)
- [Gitleaks releases and usage](https://github.com/gitleaks/gitleaks)
