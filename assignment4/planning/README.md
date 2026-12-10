# Planning and Traceability

This directory keeps the Assignment 4 plan, its decision history and its
development records inside the assignment. All text is English and ASCII. A
prompt written in another language is translated before it is recorded here.

## Files and ownership

| Path | Purpose | Updated by |
| --- | --- | --- |
| `IMPLEMENTATION_PLAN.md` | Application, architecture, features, safety, evaluation, deployment, deliverables, risks, owner prerequisites | Reviewed documentation edit |
| `MILESTONES.md` | Milestones, their order and their exit criteria | Reviewed documentation edit |
| `milestones.json` | Machine-readable milestone definitions with prose exit lines; holds no status | Owner-approved plan changes only |
| `REQUIREMENTS.md` | Every gradable clause of the handout with a requirement ID | Reviewed edit; `workflow.py trace` |
| `TEST_PLAN.md` | Every check, its method, its pass condition, its milestone and the requirements it covers; the exit checks of each milestone | Reviewed edit; `workflow.py trace` and the tests |
| `SUBMISSION_CHECKLIST.md` | What is uploaded, in which form, the archive contents (ADR 0016, accepted by ADR 0018) and the last steps in order | Reviewed documentation edit |
| `STATUS.md` | Generated milestone summary | `workflow.py status` |
| `decisions/` | Numbered decision records | Agent capture; a change is a new record |
| `prompts/` | Material owner prompts as labeled English translations | Agent capture |
| `events/` | Append-only ledger of sealed JSON events | `workflow.py` only |
| `evidence/` | Immutable reports and snapshots | `workflow.py check --record` and reviewed reports |

Generated status is not evidence. A test result proves that test at that
revision and nothing later.

## Decision index

The status column is a summary; the decision file governs. A record is accepted
or replaced only by a later record (see Record formats). Where a later record
changes a part of an earlier one without a `- Supersedes:` line, the earlier
record's status cell names the later record and the part it changes.

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](decisions/0001-workflow-of-earlier-assignments-carried-as-process.md) | The workflow of Assignments 1 to 3 is carried over as a process | accepted by ADR 0018 |
| [0002](decisions/0002-no-file-from-earlier-assignments.md) | No application file from an earlier assignment enters Assignment 4 | accepted by ADR 0015 |
| [0003](decisions/0003-application-accounts-payable-exception-desk.md) | Application: an accounts-payable exception desk | accepted by ADR 0015 |
| [0004](decisions/0004-claimed-advanced-features-and-the-claim-rule.md) | Claimed advanced features, the claim rule and the cut order | accepted by ADR 0015; ADR 0017 item 4f withdraws its memory reason (pending approvals survive restart and redeploy) and item 7g tightens the M10 rehearsal gate of claim rule 3; ADR 0020 items 4 and 7 (agent reading) count its triggers in calendar days and make the date triggers report points |
| [0005](decisions/0005-architecture-services-frameworks-and-boundaries.md) | Architecture: services, frameworks and trust boundaries | accepted by ADR 0015; spike items are assumptions until M1; ADR 0017 item 2 corrects step 1 of its approval seam (the request row is written before the interrupt node) and item 4 refines its grants |
| [0006](decisions/0006-model-access-and-the-course-priority-order.md) | Model access and the course priority order | accepted by ADR 0015; items 2 and 3 replaced by ADR 0036 |
| [0007](decisions/0007-deployment-topology-and-persistence.md) | Deployment topology and persistence | accepted by ADR 0015 |
| [0008](decisions/0008-safety-subsystem-and-evaluation-method.md) | Safety subsystem and evaluation method | accepted by ADR 0015; ADR 0017 items 7a, 7h and 13 refine its baseline, its evaluation controller and ablations, and its result of record |
| [0009](decisions/0009-continuous-integration-for-assignment-4.md) | Continuous integration for Assignment 4 | accepted by ADR 0015 |
| [0010](decisions/0010-attribution-separator-and-ascii-rule.md) | Attribution separator and the ASCII rule | accepted by ADR 0015; ADR 0021 item 4 adds a second kind of exempt line, the attribution entry in `PROCESS_LOG.md` |
| [0011](decisions/0011-due-date-grace-days-and-full-marks-priority.md) | Due date, grace days and the full-marks priority | accepted by ADR 0015; ADR 0019 records the due time, ADR 0023 the late rule (no late submission, no grace period) and ADR 0024 that no course document is newer than the handout; ADR 0020 item 4 counts the margins of its item 4 in calendar days, which the owner confirmed (ADR 0028) |
| [0012](decisions/0012-review-intensity.md) | Review intensity | accepted by ADR 0015 |
| [0013](decisions/0013-individual-submission-and-process-log-authorship.md) | Individual submission and process-log authorship | accepted by ADR 0015; individual submission adopted by a general approval; ADR 0021 gives the log the template's format and its length rule |
| [0014](decisions/0014-identity-and-authentication-on-every-edge.md) | Identity and authentication on every edge | accepted by ADR 0015; ADR 0017 item 10 refines it (deployed passwords are owner-set secrets) |
| [0015](decisions/0015-owner-adopts-the-recommended-plan.md) | The owner adopts the recommended plan (accepts ADR 0002 to 0014) | accepted; owner decision |
| [0016](decisions/0016-submission-archive-contents.md) | What the submission archive contains | accepted by ADR 0018; item 3 extended by ADR 0034 |
| [0017](decisions/0017-design-gate-refinements-before-code.md) | Design-gate refinements before application code | accepted; agent decision under the general approval of ADR 0015 |
| [0018](decisions/0018-owner-adopts-adr-0001-and-adr-0016.md) | The owner adopts ADR 0001 and ADR 0016 | accepted; owner decision |
| [0019](decisions/0019-due-date-recorded-budget-replanned-fallback-rule.md) | Due date recorded, day budget replanned, fallback rule applies | accepted; ADR 0020 settles the choice it left open (option A, in the agent's reading of the owner's reply), and ADR 0020 item 5 replaces the dates of its item 2 (release candidate by 2026-12-04, freeze by 2026-12-06), which the owner confirmed (ADR 0028); ADR 0023 states the late rule that its item 1 left unstated |
| [0020](decisions/0020-owner-keeps-scope-and-counts-every-day.md) | The owner keeps the scope and counts every day as working time | accepted; items 1 and 2 are the owner's decision; items 3 to 7 (option A, calendar days, M1 and M2 in parallel, report points) are the agent's reading; the owner confirmed M1 and M2 in parallel and the calendar-day margins (ADR 0028) |
| [0021](decisions/0021-process-log-follows-the-earlier-template.md) | The process log follows the template of the earlier assignments | accepted; owner decision with agent decisions on length and format; ADR 0027 corrects the length estimate of its item 2 and replaces the grouping of the attribution by package with one entry per top-level code directory |
| [0022](decisions/0022-pull-request-67-merged-as-owner-exception.md) | Pull request 67 is merged as an owner-approved exception | accepted; owner decision with the agent's merge procedure |
| [0023](decisions/0023-no-late-submission-no-grace-period.md) | Assignment 4 accepts no late submission and has no grace period | accepted; owner statement of a course rule |
| [0024](decisions/0024-no-course-document-newer-than-the-handout.md) | No course document is newer than the handout | accepted; owner statement of a fact about the course |
| [0025](decisions/0025-ledger-and-check-hardened-after-the-pr68-review.md) | The ledger and the check are hardened after the pull request 68 review | accepted; agent decision under the owner's instruction to fix the findings |
| [0026](decisions/0026-test-plan-rules-corrected-after-the-pr68-review.md) | Test-plan rules corrected after the pull request 68 review | accepted; agent decision under the owner's instruction to fix the findings |
| [0027](decisions/0027-process-log-budget-and-attribution-unit.md) | Process-log budget and attribution unit | accepted; agent decision under the delegation of ADR 0021 |
| [0028](decisions/0028-owner-confirms-m1-m2-parallel-and-calendar-margins.md) | The owner confirms M1 and M2 in parallel and the calendar-day margins | accepted; owner decision |
| [0029](decisions/0029-public-citations-are-not-personal-data.md) | Public citations are not personal data under the repository rule | accepted; owner decision |
| [0030](decisions/0030-ledger-fixes-from-the-bug-hunt-of-the-fix-round.md) | Ledger fixes from the bug hunt of the fix round | accepted; agent decision under the owner's instruction to fix the findings |
| [0031](decisions/0031-coordination-of-m1-and-m2-in-parallel.md) | Coordination of M1 and M2, which run in parallel | accepted; agent decision agreed between the M1 and M2 sessions |
| [0032](decisions/0032-dependency-groups-lock-file-and-cooling-window.md) | Dependency groups, the lock file and a cooling window for new releases | accepted; agent decision under the owner's instruction to start M1 |
| [0033](decisions/0033-what-the-a2-redelivered-resume-gate-counts.md) | What the A-2 gate on a redelivered resume counts | accepted; agent decision under the owner's instruction to start M1 |
| [0034](decisions/0034-the-spike-code-stays-out-of-the-submission-archive.md) | The spike code stays out of the submission archive | accepted; agent decision after the owner stated no preference; extends item 3 of ADR 0016 |
| [0035](decisions/0035-owner-decisions-for-the-live-m1-spikes.md) | The owner's decisions for the live M1 spikes | accepted; owner decision |
| [0036](decisions/0036-model-routes-api-keys-only-no-nim-claude-preferred.md) | Model routes: API keys only, no NVIDIA NIM, the Claude API preferred | accepted; owner decision, relayed from a side session; replaces items 2 and 3 of ADR 0006 |
| [0037](decisions/0037-what-the-a4-ddl-right-gate-counts-on-cloud-sql.md) | What the A-4 gate on DDL rights counts on Cloud SQL | accepted; owner decision on the agent's proposal after the first live A-4 result, under rule 2 of the test plan |
| [0038](decisions/0038-spike-a1-blocking-sends-only-and-the-first-a2a-go.md) | Spike A-1: blocking sends only, and the first A2A go | accepted; agent decision on the A-1 result under the owner's instruction to start M1 |
| [0039](decisions/0039-a3-pins-claude-haiku-5-5-primary-and-gemini-3-5-flash-lite-fallback.md) | Spike A-3 pins claude-haiku-5-5 as primary and gemini-3.5-flash-lite as fallback | accepted; the primary is the owner's decision; the fallback and the way the results are reported are the agent's decision under ADR 0036, item 4 |
| [0040](decisions/0040-tests-name-the-checks-they-implement.md) | Tests name the checks they implement | accepted; agent decision under the owner's instruction to continue M1; fixes the convention of rule 3 of the test plan |
| [0041](decisions/0041-test-set-specification-draft-and-its-decisions.md) | The test-set specification draft of M2 and its decisions | accepted; agent decisions under the owner's instruction to start M2 |
| [0042](decisions/0042-design-of-m2-world-generator-schema-and-oracles.md) | Design of M2: world, generator, schema and oracles | accepted; agent decision under the owner's instruction to start M2 |
| [0043](decisions/0043-generator-rulings-d1-to-d79-for-the-m2-world.md) | Generator rulings D1 to D79 for the M2 world | accepted; agent decisions under the owner's instruction to start M2 |
| [0044](decisions/0044-the-a4-workflow-runs-its-three-test-runs-as-parallel-jobs.md) | The A4 workflow runs its three test runs as parallel jobs | accepted; agent proposal under the owner's approval of a root CI change for M2 |
| [0051](decisions/0051-coordination-of-m3-with-m2-in-parallel.md) | Coordination of M3 with M2, which run in parallel | accepted; agent decision agreed between the M3 and M2 sessions |
| [0052](decisions/0052-design-of-the-m3-skeleton-before-m2-merges.md) | Design of the M3 skeleton built before M2 merges | accepted; agent decisions under the owner's instruction to start the M2-independent parts of M3 |
| [0053](decisions/0053-the-oracle-snapshot-exporter-is-written-in-m3.md) | The oracle snapshot exporter is written in M3 | accepted; the owner's decision, relayed by the M2 session; changes item 2(b) of ADR 0051 |
| [0054](decisions/0054-the-m3-end-to-end-path-on-the-merged-schema.md) | The M3 end-to-end path on the merged schema | accepted; agent decisions under the owner's instruction to carry M3 to its acceptance |
| [0055](decisions/0055-m3-implementation-choices-and-deployed-secrets.md) | M3 implementation choices and the deployed secrets | accepted; items 1 and 2 the owner's decisions, items 3 to 9 agent decisions |
| [0056](decisions/0056-spike-a6-questions-gate-reading-and-hybrid-retrieval.md) | Spike A-6: questions, gate reading and hybrid retrieval | accepted; item 3 the owner's decision, items 1, 2 and 4 to 8 agent decisions |
| [0057](decisions/0057-the-thin-agent-the-a5-case-set-and-m3-check-readings.md) | The thin agent, the A-5 case set and readings of four M3 checks | accepted; item 2 the owner's decision, item 7 on the owner's approval, the rest agent decisions |
| [0058](decisions/0058-the-a9-kill-criterion-on-cloud-run.md) | The A-9 kill criterion on Cloud Run | accepted; the owner's decision |
| [0059](decisions/0059-pair-the-m4-planning-ablation-with-its-full-run.md) | Pair the M4 planning ablation with its full run | accepted; agent implementation of the M4 evaluation criteria |
| [0060](decisions/0060-revalidate-completed-work-on-vendor-resume.md) | Revalidate completed work on vendor resume | accepted; agent implementation of the M4 wait check |
| [0061](decisions/0061-separate-rehearsal-from-qualifying-planning-evidence.md) | Separate rehearsal from qualifying planning evidence | accepted; M4 evidence provenance, accounting and originality preview |
| [0062](decisions/0062-differential-injection-test-of-m4.md) | The differential injection test of M4 and what it found | accepted; T-SAFE-16 arms, doubles and invariants; one gate packet fix |
| [0063](decisions/0063-m3-follow-ups-and-the-evidence-of-a-failed-verification.md) | The follow-ups of M3 and the evidence of a failed verification | accepted; M10 and M12 carry two items; T-PLAN-08 fix and a second paid pass |
| [0064](decisions/0064-a-continued-plan-establishes-its-completed-steps-again.md) | A continued plan establishes its completed steps again | accepted; agent decision; closes the known limit of ADR 0090 on a segment that dies between two steps |
| [0065](decisions/0065-the-guard-also-covers-the-vendor-contact-and-the-approval-request.md) | The guard also covers the vendor contact and the approval request | accepted; agent decision; from M8's seam audit |
| [0066](decisions/0066-the-merge-of-m6-into-m7.md) | The merge of M6 into M7 | accepted; agent decision on the seam of two milestones; no rule or schema changes |
| [0067](decisions/0067-the-vendor-channel-and-desk-memory-on-cloud-run-for-t-mem-03.md) | The vendor channel and desk memory on Cloud Run for T-MEM-03 | accepted; the owner's decision with agent decisions under it; replaces ADR 0092 item 5 and part of ADR 0091 item 10 for the deployed topology |
| [0068](decisions/0068-desks-question-goes-to-the-vendor-reply-reader.md) | Desk's question goes to the vendor reply reader | accepted; the owner chose the fix, wording an agent decision; the acceptance rule of desk.vendors.facts is unchanged |
| [0069](decisions/0069-a-later-round-asks-only-lines-desk-asked.md) | A later round asks only lines desk asked | accepted; agent decision on a hardening fix in M7's area; no schema changes |
| [0071](decisions/0071-design-of-the-m5-iterative-retrieval.md) | Design of the M5 iterative retrieval and readings of its checks | accepted; agent decisions under the owner's instruction |
| [0072](decisions/0072-the-registry-property-lands-after-the-round-1-run.md) | The registry property lands after the round-1 planted-document run | accepted; the owner's decision (option A), items 4 and 5 the agent's reading |
| [0073](decisions/0073-m5-changes-after-the-tuning-runs-and-the-review.md) | M5 changes after the tuning runs and the review | accepted; agent decisions, item 9 on the owner's option A, item 11 open for the owner |
| [0074](decisions/0074-readings-and-corrections-from-the-audit-of-the-m5-exit-checks.md) | Readings and corrections from the audit of the M5 exit checks | accepted; agent decisions |
| [0075](decisions/0075-the-loop-inside-m4-plans.md) | The loop inside M4 plans | accepted; agent decisions on the merge with main |
| [0076](decisions/0076-the-seams-of-m5-with-m6-and-m7.md) | The seams of M5 with M6 and M7 | accepted; agent decisions on the stack; the tool budget counts desk's own requests |
| [0077](decisions/0077-the-further-samples-of-the-strict-reading.md) | The further samples of ADR 0074 item 2 | accepted; the owner approved the download, the readings are the agent's |
| [0081](decisions/0081-design-of-the-m6-approval-seam.md) | Design of the M6 approval seam | accepted; agent decisions under the owner's instruction to start M4 to M8; items 4, 9 and 12 agreed with the M4 and M8 sessions |
| [0082](decisions/0082-readings-and-corrections-of-the-m6-exit-checks.md) | Readings and corrections of the M6 exit checks | accepted; agent decisions; corrects item 4 of ADR 0081 and four checks that the first Compose run overstated |
| [0083](decisions/0083-a-resume-after-a-crash-before-the-interrupt-is-applied.md) | A resume after a crash before the interrupt is applied | accepted; agent decision on a failure of the M6 crash drill |
| [0084](decisions/0084-the-case-graph-stores-each-step-before-the-next.md) | The case graph stores each step before the next one starts | accepted; agent decision on the second failure of the M6 crash drill; adds to ADR 0083 |
| [0085](decisions/0085-the-crash-drill-checks-the-side-of-the-request-row.md) | The crash drill checks on which side of the request row it killed | accepted; agent correction of the drill |
| [0086](decisions/0086-a-thread-with-stored-writes-and-no-checkpoint-is-open.md) | A thread whose step holds writes but no checkpoint is still open | accepted; agent decision on the third failure of the M6 crash drill; adds to ADR 0084 |
| [0087](decisions/0087-corrections-from-the-audit-of-the-m6-exit-checks.md) | Corrections from the audit of the M6 exit checks | accepted; agent decisions; corrects items 4 and 5 and the consequences of ADR 0081, items 3 and 4 of ADR 0082 and item 2 of ADR 0085 |
| [0088](decisions/0088-corrections-from-the-second-audit-of-m6.md) | Corrections from the second audit of M6 | accepted; agent decisions; completes ADR 0087 |
| [0089](decisions/0089-the-limits-that-the-third-audit-of-m6-left.md) | The limits that the third audit of M6 left | accepted; agent decision; two known limits |
| [0090](decisions/0090-what-the-merge-of-m4-changed-in-m6.md) | What the merge of M4 changed in M6 | accepted; agent decision; corrects item 9 of ADR 0081 on the stored diff |
| [0091](decisions/0091-design-of-the-m7-a2a-link-personas-and-frame-capture.md) | Design of the M7 A2A link, the vendor personas and the frame capture | accepted; agent decisions, item 12 waits for the owner |
| [0092](decisions/0092-m7-implementation-choices-and-corrections-to-adr-0091.md) | M7 implementation choices and corrections to ADR 0091 | accepted; agent decisions, item 9 waits for the owner |
| [0093](decisions/0093-a2a-sdk-joins-the-runtime-dependencies.md) | a2a-sdk joins the runtime dependencies | accepted; the owner's decision |
| [0094](decisions/0094-the-dispute-step-loses-its-vendor-field.md) | The dispute step loses its vendor field | accepted; the owner's decision |
| [0095](decisions/0095-two-check-rows-time-a-vendor-turn.md) | Two check rows time a vendor turn | accepted; the owner's decision, the second row's number the agent's |
| [0096](decisions/0096-m7-on-the-planner-of-m4.md) | M7 on the planner of M4 | accepted; the owner's instruction, the items the agent's |
| [0097](decisions/0097-how-the-live-evaluation-of-m7-runs.md) | How the live evaluation of M7 runs | accepted by the agent within the owner's approvals |
| [0098](decisions/0098-the-second-a2a-go-or-no-go.md) | The second A2A go or no-go | superseded by 0100 |
| [0099](decisions/0099-corrections-after-the-two-audits-of-m7.md) | Corrections after the two audits of M7 | accepted; the agent's, after two audits |
| [0100](decisions/0100-the-second-a2a-go-or-no-go-after-the-audits.md) | The second A2A go or no-go, after the audits | accepted by the agent on the rule of ADR 0004: go; supersedes 0098 |
| [0101](decisions/0101-design-of-the-m8-memory-write-path-and-recall.md) | Design of the M8 memory write path and recall | accepted; agent decisions under the owner's instruction to advance M4 to M8; item 9 is a question to the owner |
| [0102](decisions/0102-planstep-gains-memory-refs.md) | PlanStep gains the optional field memory_refs | accepted; the owner's decision (option A); item 4 an agent decision |
| [0103](decisions/0103-memory-write-rules-after-the-independent-review.md) | Memory write and recall rules after the independent review | accepted; agent decisions under the owner's instruction to advance M4 to M8 |
| [0104](decisions/0104-a-remembered-factor-counts-only-while-the-line-reconciles.md) | A remembered factor counts only while the line reconciles, and what memory keeps of a reply | accepted; agent decisions under the owner's instruction to advance M4 to M8 |
| [0105](decisions/0105-m8-on-the-merged-m4-and-m6-build.md) | M8 on the merged M4 and M6 build | accepted; agent decisions under the owner's instruction to advance M8 |
| [0106](decisions/0106-the-filter-of-t-adv-07-is-the-recall-filter-of-m8.md) | The filter of T-ADV-07 is the recall filter of M8 | accepted; item 1 the owner's decision, items 2 and 3 agent decisions |
| [0107](decisions/0107-memory-on-the-merged-payable-and-the-seam-audit.md) | Memory on the merged payable, and the seam audit | accepted; agent decisions; refines ADR 0104 |
| [0108](decisions/0108-memory-on-the-vendor-channel.md) | Memory on the vendor channel | accepted; agent decisions under the owner's instruction to advance M8 |
| [0109](decisions/0109-the-seam-of-m8-with-m5-and-m7-and-its-second-audit.md) | The seam of M8 with M5 and M7, and its second audit | accepted; agent decisions; refines ADR 0107 and ADR 0108 |
| [0110](decisions/0110-delivery-at-the-channel-of-entry-for-t-adv-07.md) | Delivery at the channel of entry for T-ADV-07 | accepted; item 1 the owner's decision, items 2 to 4 agent decisions; settles ADR 0106 item 3 |
| [0111](decisions/0111-m9-scope-and-the-plan-table.md) | M9 scope and the plan table | accepted; agent decisions under the owner's instruction to start M9 |
| [0112](decisions/0112-daily-payment-caps-inside-the-payment-transaction.md) | Daily payment caps inside the payment transaction | accepted; agent decisions under the owner's instruction to start M9 |
| [0113](decisions/0113-ingress-limits-and-their-counters.md) | Ingress limits and their counters | accepted; agent decisions under the owner's instruction to start M9 |
| [0114](decisions/0114-redaction-of-every-output.md) | Redaction of every output | accepted; agent decisions under the owner's instruction to start M9 |
| [0115](decisions/0115-the-outbound-block-list.md) | The outbound block list | accepted; agent decisions under the owner's instruction to start M9 |
| [0116](decisions/0116-test-only-wiring-leaves-the-production-images.md) | Test-only wiring leaves the production images | accepted; item 1 the owner's decision, items 2 to 7 agent decisions |
| [0117](decisions/0117-the-layer-gaps-of-m9.md) | The layer gaps of M9 | accepted; agent decisions under the owner's instruction to start M9 |
| [0118](decisions/0118-the-red-team-page.md) | The red-team page | accepted; agent decisions under the owner's instruction to start M9 |
| [0119](decisions/0119-the-readers-numbers-must-be-on-the-page.md) | The reader's numbers must be on the page | accepted; agent decision answering a finding of T-SAFE-17 |
| [0120](decisions/0120-section-10-resolved-to-variant-a-at-sealing.md) | Section 10 resolved to Variant A at sealing | accepted; agent decision following ADR 0100 and the sealing procedure |
| [0121](decisions/0121-the-differential-injection-test-of-m9.md) | The differential injection test of M9 | accepted; agent decisions under the owner's instruction to start M9 |
| [0122](decisions/0122-the-guardrail-registry.md) | The guardrail registry | accepted; agent decisions under the owner's instruction to start M9 |
| [0123](decisions/0123-the-development-checks-dv-1-and-dv-2.md) | The development checks DV-1 and DV-2 | accepted; agent decisions carrying out ADR 0041 item 6 |
| [0124](decisions/0124-the-compose-and-fail-closed-checks-of-m9.md) | The Compose and fail-closed checks of M9 | accepted; agent decisions under the owner's instruction to start M9 |
| [0125](decisions/0125-t-gate-97-on-the-merged-build-and-the-bank-details-question.md) | T-GATE-97 on the merged build and the bank-details question | accepted; agent decisions under the owner's instruction to start M9 |
| [0126](decisions/0126-measured-floors-of-the-case-budgets.md) | Measured floors of the case budgets | accepted; the owner chose the direction, the agent measured the values |
| [0127](decisions/0127-measured-floor-of-the-per-vendor-rate-limit.md) | Measured floor of the per-vendor rate limit | accepted; the owner chose the value, the agent measured the need |
| [0128](decisions/0128-the-fault-plan-stays-in-the-production-images.md) | The fault plan stays in the production images | accepted; the owner decided |
| [0129](decisions/0129-the-merged-run-waits-for-a-slow-resumed-segment.md) | The merged run waits for a slow resumed segment | accepted; a change to the check runner only, the row condition is unchanged |
| [0130](decisions/0130-catalog-checked-repair-of-shifted-identifier-columns.md) | Catalog-checked repair of shifted identifier columns | accepted; the owner chose the approach, the agent designed the rule |
| [0131](decisions/0131-the-literal-audit-before-m9-acceptance.md) | The literal audit before M9 acceptance | accepted; the agent made this decision within the M9 scope |
| [0151](decisions/0151-coordination-of-m10-and-m11-around-m9.md) | Coordination of M10 and M11 around M9 | accepted; agent decisions under the owner's instruction to start the M9-independent parts |
| [0152](decisions/0152-the-owners-release-candidate-choices.md) | The owner's release-candidate choices | accepted; the owner decided each item, the agent wrote the method |
| [0153](decisions/0153-the-harness-reaches-no-src-module.md) | The harness reaches no src/ module | accepted; the owner chose the narrow mirror, the agent designed both parts with M11 |
| [0154](decisions/0154-the-dependency-corpus-and-generator-output-for-t-src-08.md) | The dependency corpus and generator output for T-SRC-08 | accepted; the owner allowed the downloads and chose the rule, the agent built the corpus |
| [0155](decisions/0155-t-safe-20-is-judged-outside-the-round-2-attack-window.md) | T-SAFE-20 is judged outside the round-2 attack window | accepted; agent decisions agreed with M11 |
| [0156](decisions/0156-the-deployed-atk-03-plant-runs-in-the-migrate-image.md) | The deployed ATK-03 plant runs in the migrate image | accepted; agent decisions on M11's request, the cloud smoke run waits for the owner |
| [0157](decisions/0157-the-drill-states-and-the-paused-ticks.md) | The drill states and the paused ticks | accepted; agent decisions inside the approved drills |
| [0158](decisions/0158-the-deployed-export-the-spend-window-and-fallback-runs.md) | The deployed export, the spend window and fallback runs | accepted; agent decisions inside the approved dress rehearsal |
| [0159](decisions/0159-the-demo-world-is-regenerated-for-the-memory-recall-beat.md) | The demo world is regenerated for the memory-recall beat | accepted; the owner chose the regeneration; kept on the RC after M11's rule-D2 check |
| [0160](decisions/0160-broken-templates-answer-503-and-their-pages-need-them.md) | Broken templates answer 503, and their pages need them | accepted; agent decisions before the RC tag |
| [0161](decisions/0161-the-sealed-set-reproduces-from-the-seal-records-generator-commit.md) | The sealed set reproduces from the seal record's generator commit | accepted; the D2 recheck of 9 new demo identifiers waits on the owner in M11 |
| [0162](decisions/0162-the-regenerated-demo-world-keeps-rule-d2.md) | The regenerated demo world keeps rule D2 | accepted; 0 collisions in M11's owner-approved count-only run |
| [0163](decisions/0163-the-deployed-storyboard-runs-reset-to-the-demo-world-per-run.md) | The deployed storyboard runs reset to the demo world per run | accepted; agent decisions under the owner's pre-approval |
| [0164](decisions/0164-the-demo-content-fixes-and-entry-pages-of-t-gate-81.md) | The demo content fixes and the entry pages of T-GATE-81 | accepted; agent decisions under the owner's pre-approval |
| [0165](decisions/0165-repeated-job-arguments-and-the-second-dress-rehearsal.md) | Repeated job arguments, and the second dress rehearsal | accepted; agent decisions under the owner's pre-approval |
| [0166](decisions/0166-a-gemini-key-holds-a-dot-and-the-second-release-candidate.md) | A Gemini key holds a dot, and the second release candidate | accepted; the owner checked the key's character classes; agent decisions under the owner's pre-approval |
| [0167](decisions/0167-the-uptime-checks-json-path-content-is-a-json-value.md) | The uptime check's JSON path content is a JSON value | accepted; agent decision under the owner's pre-approval |
| [0168](decisions/0168-three-service-defects-from-t-gate-42-and-the-third-release-candidate.md) | Three service defects from T-GATE-42, and the third release candidate | accepted; agent decisions under the owner's pre-approval |
| [0169](decisions/0169-the-demo-browser-keeps-its-session-through-the-redeploy-and-reads-counterparty-through-a-local-proxy.md) | The demo browser keeps its session through the redeploy and reads counterparty through a local proxy | accepted; agent decision under the owner's pre-approval |
| [0170](decisions/0170-counterparty-loads-its-model-sdks-at-start-and-the-fourth-release-candidate.md) | counterparty loads its model SDKs at start, and the fourth release candidate | accepted; agent decision under the owner's pre-approval |
| [0171](decisions/0171-the-demo-driver-matches-cloud-revision-names-with-their-service-prefix.md) | The demo driver matches cloud revision names with their service prefix | accepted; agent decision under the owner's pre-approval |
| [0172](decisions/0172-a-first-queue-reload-that-ends-a-wait-is-no-model-wait.md) | A first queue reload that ends a wait is no model wait | accepted; agent decision under the owner's pre-approval |
| [0173](decisions/0173-the-video-narration-is-text-to-speech-audio-with-captions.md) | The video narration is text-to-speech audio with captions | accepted; the owner chose TTS narration and the tool, the agent the rate and the silence rule |
| [0174](decisions/0174-the-video-is-recorded-in-segments.md) | The video is recorded in segments | accepted; the owner chose segments, the agent the segment list and the identifier rule |
| [0175](decisions/0175-the-scale-in-judge-lists-superseded-revisions.md) | The scale-in judge lists superseded revisions instead of failing on them | accepted; agent decision under the owner's pre-approval |
| [0176](decisions/0176-the-memory-beat-judge-counts-new-instances-from-the-redeploy-start.md) | The memory-beat judge counts new instances from the redeploy's start | accepted; agent decision under the owner's pre-approval |
| [0177](decisions/0177-t-dep-05-is-waived-after-three-attempts.md) | T-DEP-05 is waived after three attempts on release candidate 4 | accepted; owner decision |
| [0181](decisions/0181-the-analysis-plan-of-the-result-of-record.md) | The analysis plan of the result of record | accepted; the owner chose the quantile method, the pooled interval and the token definition; the agent proposed the rest |
| [0182](decisions/0182-the-m11-campaign-plan.md) | The M11 campaign plan | accepted; the owner chose the build, the ceiling, the priority and the topology; the agent's recommendations for the rest, under the owner's pre-approval |
| [0183](decisions/0183-attack-round-2-runs-before-the-held-out-world-load.md) | Attack round 2 runs before the held-out world load | accepted; the agent's recommendation under the owner's pre-approval |
| [0184](decisions/0184-attack-round-2-moves-after-the-campaign-passes.md) | Attack round 2 moves after the campaign passes | accepted; the agent's recommendation under the owner's pre-approval |
| [0185](decisions/0185-rows-run-while-the-campaign-host-slept.md) | Rows run while the campaign host slept | accepted; the agent's recommendation under the owner's pre-approval; ADR 0188 refines item 5 (the failure mode of a flagged full-system row) |
| [0186](decisions/0186-the-weekly-cost-is-estimated-from-list-prices-and-measured-quantities.md) | The weekly cost is estimated from list prices and measured quantities | accepted; the owner's choice of estimates, the agent's method under the pre-approval |
| [0187](decisions/0187-t-adv-08-is-waived-because-four-catalog-entries-have-no-counted-round-2-run.md) | T-ADV-08 is waived because four catalog entries have no counted round-2 run | accepted; the agent's recommendation under the owner's pre-approval |
| [0188](decisions/0188-a-flagged-row-keeps-the-failure-mode-its-trace-shows.md) | A flagged row whose trace shows a system mechanism keeps that mechanism's failure mode | accepted; the agent's recommendation under the owner's pre-approval |
| [0189](decisions/0189-t-plan-04-is-not-met-in-passes-1-and-3-and-is-waived-with-the-failure-stated.md) | T-PLAN-04 is not met in passes 1 and 3 and is waived with the failure stated | accepted; the agent's recommendation under the owner's pre-approval |
| [0211](decisions/0211-m12-early-start-deliverable-wording-and-evidence-copies.md) | M12 early start: deliverable wording and evidence copies | proposed, accepted by ADR 0220; the agent applied the recommended forms under the coordinating brief; the owner confirms in M12 |
| [0212](decisions/0212-t-src-01-compares-the-release-with-the-freeze-event-revision.md) | T-SRC-01 compares the release with the freeze event's revision | proposed, accepted by ADR 0220; the agent applied the coordinating session's recommendation (b55335c0; the T-SRC checker lives under planning/); the owner confirms in M12 |
| [0213](decisions/0213-the-m11-campaign-rows-ship-in-docs-evidence.md) | The M11 campaign rows ship in docs/evidence | accepted by the agent under the owner's unattended M12 instruction; 33 files copied byte-identically and checked against their pins; the owner may reverse it |
| [0214](decisions/0214-the-demo-video-is-assembled-from-frames-of-the-deployed-run.md) | The demo video is assembled from frames of a deployed run | proposed, accepted by ADR 0220; fallback MP4 from run m10-g82-01 built, live runner ready; the owner chooses which MP4 is uploaded |
| [0215](decisions/0215-adapted-from-lines-that-are-not-outside-attributions.md) | Adapted-from lines that are not outside attributions | proposed, accepted by ADR 0220; six deploy/cloud docstrings name the project's own M1 spike, and the checker's pattern text and fixtures are not attributions; no release file changes |
| [0216](decisions/0216-m12-audit-findings-left-as-literal-failures.md) | M12 audit findings left as literal failures | proposed, accepted by ADR 0220; T-ADV-16/17 (no response id, milestone builds), T-SRC-03 (archive-only copy), Guardrail 6 key, T-SRC-07/16 owner steps, macOS say inventory |
| [0217](decisions/0217-process-log-narrative-shorter-than-200-words-at-the-owners-request.md) | Process log narrative shorter than 200 words at the owner's request | proposed, accepted by ADR 0218; narrative about 125 words, sections 4 and 5 fuller, file within 200 to 300; T-LOG-10 narrative count fails literally |
| [0218](decisions/0218-owner-accepts-adr-0217-with-the-process-log-approval.md) | The owner accepts ADR 0217 with the process log approval | accepted; PROCESS_LOG.md SHA-256 78611ede approved (T-LOG-06); narrative 124 words by the owner's decision |
| [0219](decisions/0219-macos-say-stays-in-the-tool-list-with-an-inventory-addendum.md) | macOS say stays in the tool list with an inventory addendum | accepted; owner decision; pinned inventory file names macOS say (late, T-LOG-07 literal fail for it); settles ADR 0216 item 5 |
| [0220](decisions/0220-owner-accepts-adr-0211-0212-0214-0215-0216.md) | The owner accepts ADR 0211, 0212, 0214, 0215 and 0216 | accepted; owner decision; the fallback MP4 is the upload unless a live one is recorded |
| [0221](decisions/0221-process-log-at-304-words-by-the-owners-decision.md) | Process log at 304 words by the owner's decision | accepted; owner's own section 5; 304 of 300 whitespace tokens, T-LOG-01 and T-LOG-10 fail on the whole-file count |

## Routine commands

Run from the assignment directory, with Python 3.12 or later:

```sh
python3 scripts/workflow.py status
python3 scripts/workflow.py check
python3 scripts/workflow.py check --staged
python3 scripts/workflow.py trace
python3 -m unittest discover -s tests -p "test_*.py"
python3 scripts/workflow.py record --kind decision --summary "Describe the decision in English" --evidence planning/decisions/<file>.md
```

- Run `status` before `check`; the check fails when `STATUS.md` is missing or
  stale.
- The linter, the formatter and the type checker run in the locked
  environment, at the versions that `uv.lock` holds; their commands are in
  `AGENTS.md`.
- `check` writes nothing. `check --record` stores its report under `evidence/`
  and appends a ledger event.
- `check --staged` exports the whole index of the assignment directory to a
  temporary directory and runs every rule on it, so it answers what the next
  commit will contain.
- `trace` reports requirement coverage. It fails until the test plan covers
  every applicable requirement and every decision that takes a row out of scope
  is accepted. A check whose every cited requirement is out of scope by an
  accepted decision is retired, and `trace` lists it with that decision
  instead of reporting a gap (`TEST_PLAN.md`, rule 6).
- Valid milestone states are `pending`, `in_progress`, `complete` and `blocked`.
  `complete` needs an acceptance report under `evidence/` that settles every
  exit check of the milestone.

## Record formats

- Prompt record: `prompts/YYYY-MM-DDTHHMMSSZ-kebab-case.md` with the header
  lines `- Captured at (UTC):`, `- Source:`, `- Capture mode:`, `- Milestone:`
  and the sections `## Translated request` and `## Agent interpretation`.
- Decision record: `decisions/NNNN-kebab-case.md`, first line
  `# ADR NNNN: Title`, header lines `- Captured at (UTC):`, `- Status:`,
  `- Milestone:`, `- Source:`, sections `## Context`, `## Decision`,
  `## Alternatives`, `## Consequences`, and the phrases `Grading risk` and
  `Technical risk` in the consequences.
- The `- Status:` line starts with one of: proposed, open, accepted,
  superseded, rejected. A recorded file is never edited to change it. A later
  record accepts an earlier one with a header line `- Accepts: ADR NNNN`
  (several numbers allowed, comma separated) and replaces one with
  `- Supersedes: ADR NNNN`. Such a line takes effect only in a record whose own Status is accepted and that has a higher number than the record it names; a drafted proposal accepts nothing.
- Requirement row: a table whose header starts with `ID` and has an `Applies`
  column. IDs look like `OBJ-01`. A row for something that was not chosen says
  `not selected (ADR NNNN)` or `not applicable (ADR NNNN)`. The cited record
  must exist, and `trace` reports a gap while it is not accepted. A row is
  never deleted: when an accepted record removes a feature from the claim
  list, the rows of that feature change to `not selected (ADR NNNN)`.
- Check row: a table whose header starts with `ID` and has `Milestone` and
  `Requirements` columns. IDs look like `T-OBJ-01`; a check written from the
  grader's seat looks like `GV-01`. A row is never deleted. A check whose every
  cited requirement is out of scope by an accepted record is retired and keeps
  its citations; a check that also cites a requirement in scope stays an
  ordinary check and loses only its citations of the rows taken out of scope.
  The count lines of `REQUIREMENTS.md` and `TEST_PLAN.md` change in the same
  edit as the register rows (`TEST_PLAN.md`, rule 6).
- Acceptance report: a JSON file under `evidence/` with the fields `schema`,
  `milestone` and `checks`, one entry per exit check of the milestone. A passed
  entry cites evidence files under `planning/evidence/` other than the report
  itself; a ledger event is cited through such a file (`TEST_PLAN.md`, rule 9).
  A waived entry names a decision record whose effective status is accepted;
  in a report written after a cut, a retired check is waived with the record
  that took its requirements out of scope. Example:

  ```json
  {
    "schema": "a4-acceptance/1",
    "milestone": "M0",
    "checks": [
      {"id": "T-OBJ-01", "status": "pass",
       "evidence": [{"path": "planning/evidence/run.json", "sha256": "<digest>"}]},
      {"id": "T-OBJ-02", "status": "waived", "decision": "ADR 0015"}
    ]
  }
  ```

`workflow.py check` verifies the prompt and decision formats and that every
decision is linked from the index above. `workflow.py trace` verifies the
requirement and check tables.

## Evidence rules

- Record what happened, and keep plan, attempt, failure, correction and verified
  outcome apart.
- A file that a ledger event references is hashed and must stay unchanged. Put a
  new result in a new file. A plan or a status page is not evidence; snapshot it
  first when an event needs it.
- Only a withdrawal event (`record --kind withdrawal`) releases a pin, or one
  citation of an acceptance report that only replaced milestone completions
  pin, for a file that breaks a content rule or holds data that must not stay,
  never to change what a record says. The latest completion of a milestone
  keeps its pins and the citations of its report until a reopen or a newer
  completion of that milestone replaces it. The earlier event stays, the check
  stops comparing that one pin or citation, and the corrected file is recorded
  again (ADR 0025, ADR 0030; `AGENTS.md`, Event ledger and evidence).
- Evidence must not be an ignored file, a file under a skipped directory, a
  symbolic link, a forbidden file name in any letter case, or a file the check
  would fail; `workflow.py` refuses it before pinning it, and the check applies
  the location rules to the evidence of every event. A decision or prompt
  record is pinned only by an event of its own kind, and an acceptance report
  is refused, whichever event pins it, while a file it cites would be refused.
- Each event stores `previous`, the ids of the ledger tips when it was written.
  The check detects an edited or renamed event, a missing predecessor, and
  inside Git any committed event that was deleted or changed. The comparison
  is with the last commit: the newest event is protected only once it is
  committed, and a commit that itself carries a deletion does not show in the
  plain check. `check --base origin/main`, part of the push gate, also
  compares the ledger with the commit where the branch meets `origin/main`.
- Every event is stamped later than the tips it names; while the clock reads
  no later than a tip, recording is refused, and the refusal names the tip,
  which may be the side that is ahead. The check warns about every event
  stamped later than its own clock. An empty or unreadable event file is never
  a tip, and a `.partial` file that an interrupted write left holds nothing.
  The check names each in every directory that it searches (it does not
  search the skipped directories) and says how to recover; removing one is no
  deletion of an event, also once it was committed, and also when Git reports
  the removal as a rename (ADR 0030).
- Digest lists are lists of objects with `path` and `sha256` fields.
- Drafts stay outside the repository until they are final. Stage named paths
  only.
- Never give the ledger a secret, a credential, personal chat history or a raw
  authentication response. Its secret patterns are a guard, not a complete
  scanner. Review every report before committing it.
- Record observable model behavior, not hidden reasoning.

## Source inputs

The two instructor files are identified in
`evidence/a4-source-inputs-20261119.json`. They stay outside the repository.

## Release linkage

```text
Rubric clause -> requirement -> implementation -> check run -> Git commit
              -> evaluation and attack evidence -> video and slides
              -> submission archive checksum
```

Continuous-integration logs expire, so the evidence a release depends on is kept
inside the assignment.
