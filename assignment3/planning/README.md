# Planning and Traceability

This directory keeps the Assignment 3 plan, decision history, and development
records inside the assignment boundary. All text is English and ASCII; non-English
prompts are translated explicitly before they are recorded here.

## Files and ownership

| Path | Purpose | Update method |
| --- | --- | --- |
| `IMPLEMENTATION_PLAN.md` | Architecture, contracts, fault matrix, risks, owner prerequisites, credential-expiry ledger template | Reviewed documentation edit |
| `MILESTONES.md` | Milestone gates and exit checks | Reviewed documentation edit |
| `REQUIREMENTS.md` | Handout clause -> requirement -> check -> milestone | Reviewed edit; traceability test |
| `TEST_PLAN.md` | Every check, the fault matrix drills, grader tasks, held-out protocol, 48-hour window acceptance | Reviewed edit; traceability test |
| `milestones.json` | Stable milestone definitions; no status fields | Owner-authorized plan changes only |
| `STATUS.md` | Generated progress summary | `workflow.py status` |
| `SUBMISSION_CHECKLIST.md` | What is uploaded, where, and the checks before upload | Reviewed documentation edit |
| `decisions/` | Numbered decision records (ADRs) | Automatic agent capture; new or superseding record |
| `prompts/` | Material owner prompts as labeled English translations | Automatic agent capture |
| `events/` | Append-only JSON event files | Workflow utility only |
| `evidence/` | Immutable English verification reports and snapshots | Workflow check and reviewed reports |

Generated status is not evidence. A test result proves that test at that revision,
not later changes.

## Decision index

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](decisions/0001-workflow-carried-over-from-assignment-2.md) | Workflow carried over from Assignment 2, with fixes | accepted |
| [0002](decisions/0002-platform-hermes-agent-pinned.md) | Platform: Hermes Agent pinned to v0.22.7 | accepted |
| [0003](decisions/0003-cloud-model-chatgpt-oauth-with-nim-fallback.md) | Cloud model: OpenAI through ChatGPT OAuth, NVIDIA NIM fallback | accepted |
| [0004](decisions/0004-routing-proxy-contract.md) | Router: our own routing proxy and its contract | accepted |
| [0005](decisions/0005-privacy-sensitive-cloud-fallback.md) | Privacy-sensitive request while local is down: cloud fallback | accepted |
| [0006](decisions/0006-local-gemma-and-tailscale-exposure.md) | Local model gemma4:e4b and Tailscale exposure | accepted |
| [0007](decisions/0007-messaging-telegram-and-grader-web-ui.md) | Messaging: Telegram; grader surface: web UI | accepted |
| [0008](decisions/0008-advanced-integration-public-skill-tap.md) | Advanced integration: public skill tap | accepted; publishing needs approval at that moment |
| [0009](decisions/0009-features-skills-and-ledgers.md) | Features, skills, alert and activity ledgers | accepted |
| [0010](decisions/0010-google-integration-and-send-approval.md) | Google integration and enforced send approval | accepted |
| [0011](decisions/0011-persistence-single-bucket-writer.md) | Persistence: local HERMES_HOME, single bucket writer | accepted |
| [0012](decisions/0012-cloud-run-instance-deployment.md) | Deployment: Cloud Run instance, degrade in every phase | accepted |
| [0013](decisions/0013-restart-cadence-open.md) | Restart cadence | proposed; open |
| [0014](decisions/0014-ci-for-assignment-3.md) | CI enabled for Assignment 3 | accepted |
| [0015](decisions/0015-deadline-and-full-marks-priority.md) | Deadline and full-marks priority | accepted |
| [0016](decisions/0016-attribution-separator-open.md) | Separator in the attribution formats (em dash or hyphen) | proposed; open |

## Routine commands

Run from the `assignment3` directory:

```sh
python3 scripts/workflow.py status
python3 scripts/workflow.py check
python3 scripts/workflow.py check --no-record
python3 -m unittest discover -s tests -p "test_*.py" -v
python3 scripts/workflow.py record --kind decision --summary "Describe a decision in English" --evidence planning/evidence/<snapshot>
```

Run `status` before `check`; the check fails when `STATUS.md` is missing or stale.
Plain `check` writes one event and one evidence file, so it runs only on a
working branch; `check --no-record` prints the same report and writes nothing.

Valid milestone states are `pending`, `in_progress`, `complete`, and `blocked`.
Use `workflow.py milestone` only with an existing immutable evidence report that
shows the exit checks passed.

## Evidence rules

- Record what actually happened, and keep plan, attempt, failure, correction, and
  verified outcome distinct.
- Referenced evidence is hashed and must stay unchanged. Put new results in a new
  file. Mutable plans, ADR drafts, and `STATUS.md` are not immutable evidence;
  snapshot them first when an event needs them.
- Digest lists are lists of objects with `path` and `sha256` keys.
- Drafts stay outside the repository until final. Stage named paths only.
- Never give the recorder secret arguments, credentials, personal chat history,
  or raw authentication responses. Its secret patterns are a guard, not a complete
  scanner. Review each report before committing it.
- Record observable model behavior, not hidden reasoning.
- Keep small essential evidence in version control. Large or sensitive raw output
  stays outside the submission, summarized in a sanitized report.

## Source inputs

The six instructor files are identified in
`evidence/a3-source-inputs-20261111.json`. They stay outside the repository.

## Release linkage

```text
Rubric clause -> requirement -> implementation -> check run -> Git commit
              -> image digest -> Cloud Run instance -> 48-hour window evidence
              -> video -> submission ZIP checksum
```

The freeze rule and the operations allowed during the grading window are in
`../AGENTS.md`. GitHub workflow logs expire, so essential release evidence is kept
inside the assignment.
