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
| `ACCOUNT_INVENTORY.md` | Accounts, sign-ins and keys by role, with what the records say about each; no account name or value; has open rows for the owner (T-SEC-14 review half) | Reviewed documentation edit |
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
| [0002](decisions/0002-platform-hermes-agent-pinned.md) | Platform: Hermes Agent pinned to v0.22.7 | accepted; the pin is partly verified, see ADR 0022 |
| [0003](decisions/0003-cloud-model-chatgpt-oauth-with-nim-fallback.md) | Cloud model: OpenAI through ChatGPT OAuth, NVIDIA NIM fallback | accepted |
| [0004](decisions/0004-routing-proxy-contract.md) | Router: our own routing proxy and its contract | accepted |
| [0005](decisions/0005-privacy-sensitive-cloud-fallback.md) | Privacy-sensitive request while local is down: cloud fallback | accepted |
| [0006](decisions/0006-local-gemma-and-tailscale-exposure.md) | Local model gemma4:e4b and Tailscale exposure | accepted; the model choice was changed to gemma4:e2b-mlx by ADR 0020, the exposure rules stand |
| [0007](decisions/0007-messaging-telegram-and-grader-web-ui.md) | Messaging: Telegram; grader surface: web UI | accepted |
| [0008](decisions/0008-advanced-integration-public-skill-tap.md) | Advanced integration: public skill tap | accepted; publishing needs approval at that moment |
| [0009](decisions/0009-features-skills-and-ledgers.md) | Features, skills, alert and activity ledgers | accepted |
| [0010](decisions/0010-google-integration-and-send-approval.md) | Google integration and enforced send approval | accepted |
| [0011](decisions/0011-persistence-single-bucket-writer.md) | Persistence: local HERMES_HOME, single bucket writer | accepted |
| [0012](decisions/0012-cloud-run-instance-deployment.md) | Deployment: Cloud Run instance, degrade in every phase | accepted |
| [0013](decisions/0013-restart-cadence-open.md) | Restart cadence | closed by ADR 0018 |
| [0014](decisions/0014-ci-for-assignment-3.md) | CI enabled for Assignment 3 | accepted |
| [0015](decisions/0015-deadline-and-full-marks-priority.md) | Deadline and full-marks priority | accepted |
| [0016](decisions/0016-attribution-separator-open.md) | Separator in the attribution formats (em dash or hyphen) | closed by ADR 0025 |
| [0017](decisions/0017-pr42-exception-merge.md) | Pull request 42 merged as an owner-approved exception | accepted; owner-confirmed |
| [0018](decisions/0018-restart-cadence-provisional-plan-adopted.md) | Restart cadence: three-hour planned restarts in the 48-hour window, switch outside the image, paused before the video and through grading | accepted; owner-confirmed; closes ADR 0013 |
| [0019](decisions/0019-essential-checks-only.md) | Essential checks only; schedule has priority | accepted; owner-confirmed direction, the concrete list is an agent proposal |
| [0020](decisions/0020-local-model-gemma4-e2b-mlx.md) | Local model is gemma4:e2b-mlx at a 64K context | accepted by the pre-registered rule of ADR 0006; item 2 (reasoning effort) superseded by ADR 0021 item 3, see ADR 0022 |
| [0021](decisions/0021-routing-proxy-design-after-spikes.md) | Routing proxy design after the M1 spikes | accepted as an agent design under ADR 0004 |
| [0022](decisions/0022-m1-spike-gates-carried-forward.md) | M1 spike gates carried forward, gate by gate | accepted as a record under the owner-approved clean-up scope; open owner items inside |
| [0023](decisions/0023-router-plan-rows-and-open-deviations.md) | Router plan rows against the built proxy, and the open deviations | classification record; classes A and B are agent proposals, class D is open |
| [0024](decisions/0024-tavily-key-twelfth-credential.md) | The Tavily API key is the twelfth credential | accepted as an agent proposal under the owner-approved clean-up scope |
| [0025](decisions/0025-attribution-separator-ascii-hyphen.md) | Attribution separator is the ASCII hyphen, no substitution statement | accepted; owner decision |
| [0026](decisions/0026-deadline-timezone-pacific.md) | The deadline is in Pacific Time | accepted; timezone owner-stated, year and time of day still the recorded reading |
| [0027](decisions/0027-video-placement-open.md) | Where the video goes (conflict C8) | proposed; open |
| [0028](decisions/0028-m7-stack-checks-moved-from-m1.md) | M1 check parts that need the M7 stack move to M7 | accepted; owner decision, the exact list is the agent's reading |
| [0030](decisions/0030-skills-as-a-hermes-plugin.md) | Five skills delivered as one Hermes plugin; search through Tavily | accepted as an agent design under ADR 0009; the search backend may still change |
| [0031](decisions/0031-probe-confirmation-deadline-scope-and-source-label.md) | Probe confirmation, total deadline scope, and the combined source label | agent decision awaiting owner review |
| [0032](decisions/0032-m1-narrowed-scope-and-ordering-deviations-accepted.md) | M1 narrowed-scope and ordering deviations accepted as a group | accepted; owner decision, the exact list is the agent's reading |
| [0033](decisions/0033-open-m1-m3-decisions-proposals.md) | Open M1 to M3 decisions, proposals for the owner (items T1 to T4 and D1 to D10) | proposed; every item awaits the owner |
| [0034](decisions/0034-owner-accepts-adr-0033-recommendations.md) | Owner accepts the 14 recommendations of ADR 0033 as a group | accepted; owner decision |
| [0035](decisions/0035-carry-forward-open-m1-m3-clauses-and-mark.md) | Open M1 to M3 clauses carried forward unchanged; M1 to M3 marked complete with carried clauses | accepted; owner decision, the mapping is the agent's proposal |
| [0040](decisions/0040-send-approval-by-owner-telegram-command.md) | A send happens only from the owner's Telegram command | agent proposal, built on the M4 branch; confirmed by the owner as a whole in ADR 0046 |
| [0041](decisions/0041-google-broker-process.md) | Google broker as a separate loopback process | agent proposal, built on the M4 branch; confirmed by the owner as a whole in ADR 0046 |
| [0042](decisions/0042-injection-defense-taint-scan-redaction.md) | Injection defense by turn taint, pattern scan and redaction | agent proposal, built on the M4 branch; confirmed by the owner as a whole in ADR 0046 |
| [0043](decisions/0043-security-baseline-config-and-tool-surface.md) | Security baseline configuration, tool surface and open dependencies | agent proposal, built on the M4 branch; confirmed by the owner as a whole in ADR 0046 |
| [0044](decisions/0044-m4-as-built-typed-confirm-paged-review.md) | M4 as built: typed confirmation, paged review, owner chat rule and review fixes | agent proposal, built on the M4 branch; confirmed by the owner as a whole in ADR 0046 |
| [0045](decisions/0045-taint-carry-defaults-to-one-turn.md) | Taint carry defaults to one turn | accepted; the value 1 is the owner's decision, the handling of unset or unreadable values was the agent's proposal, confirmed in ADR 0046 |
| [0046](decisions/0046-owner-confirms-m4-design-and-approves-live-runs.md) | Owner confirms the M4 design and approves the live runs | points 1 to 4 are owner decisions; points 5 to 8 are agent proposals, confirmed in ADR 0048 |
| [0047](decisions/0047-m4-acceptance-builds-agent-proposals.md) | Agent proposals built during the M4 acceptance work | agent proposals, built on the M4 branch; points 1 to 8 confirmed and point 9 decided in ADR 0048 |
| [0048](decisions/0048-owner-settles-m4-open-clauses.md) | Owner settles the open M4 clauses and approves the push | accepted; owner decision, each point taken as the agent recommended |
| [0050](decisions/0050-state-sync-design.md) | State sync design: snapshot set, restore gate and marker arbiter (refines ADR 0011) | accepted as an agent design under the M5 brief; open points inside |
| [0051](decisions/0051-memory-source-plugin.md) | The source platform of a memory write is recorded by a separate plugin, `a3_memory` | accepted as an agent design; unverified inside a Hermes gateway |
| [0052](decisions/0052-profile-and-offline-parts-of-m5-checks.md) | Synthetic profile, and which parts of T-MEM-05, T-MEM-07 and T-SEC-14 are offline | proposed; point 5 accepted by ADR 0053 |
| [0053](decisions/0053-owner-accepts-m5-check-split.md) | Owner accepts the offline and deployed split of three M5 checks | accepted; owner decision |
| [0054](decisions/0054-carry-forward-open-m5-clauses-and-mark.md) | Open M5 clauses carried forward; M5 marked complete after CI on the pull-request head | accepted by ADR 0055 |
| [0055](decisions/0055-owner-accepts-adr-0054-and-account-confirmations.md) | Owner accepts ADR 0054; account and hardware confirmations | accepted; owner decision |
| [0060](decisions/0060-m6-proactive-design.md) | M6 proactive design: deliveries rendered by code through a Hermes hook, jobs with no tools, markers with logged catch-ups | accepted as an agent design under the M6 instruction; the points put to the owner were accepted in ADR 0062 |
| [0061](decisions/0061-m6-readings-for-the-owner.md) | M6 readings that need the owner (check split, rubric readings, fallback, allow-list additions) | accepted by ADR 0062 |
| [0062](decisions/0062-owner-accepts-adr-0061-and-pre-approves-m6-acceptance.md) | Owner accepts ADR 0061 and pre-approves the M6 acceptance steps | accepted; owner decision |

Numbers 0029, 0036 to 0039, 0049, 0056 to 0059 and 0063 to 0069 are unused so far; 0040
to 0049 belong to the M4 work unit, 0050 to 0059 to the M5 work unit and 0060 to 0069 to
the M6 work unit. Number 0031 was taken by the router-fix
branch, 0032, 0034 and 0035 by owner decisions and 0033 by the proposal sheet, all after M3
finished. M2 and M3 ran in parallel, and
to avoid collisions M2 kept the range 0021 to 0029 and M3 was given 0030 to 0039
(`prompts/2026-11-11T131105Z-start-m3-in-parallel-with-m2.md`, agent
interpretation). The status column is a summary; the ADR file governs.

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

The M5 offline checks (state sync, markers, memory source record, profile,
synthetic-data scan) are in `evidence/m5-offline-checks-20261113.json`. Every
bucket in them is a test double; the file lists what was not verified.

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
