# Final Rubric Audit (T-SUB-07)

> Coordinator update (2026-11-18T01:48:50Z): after this audit's last run, ADR 0102 and the
> privacy-window check (`planning/evidence/m10-privacy-and-identity-checks-20261118.json`)
> changed 16 rows as listed in the JSON's `coordinator_update`. Final counts of
> the 436 rows: pass 270, exception 49, owner 101, pending_release 14 (the ZIP
> rows, built after the owner's Process Log), pending_ci 2 (DOC-02 and SUB-33,
> closed by the workflow passing on the final pull-request heads). No row is
> partial, not run or failing.


- Captured (UTC): 2026-11-18T01:37:19Z (date -u). Tree 40d8c2c (a3/m10-submission), read only. Replaces the 20261118 files of
  the previous run; the first-pass draft of 2026-11-17 is kept unchanged. Row data: `m10-rubric-audit-20261118.json`.
- Basis: stored evidence and decision records only; no live check, test run or network call was made for this record.
- Status words: pass (a reading of ADR 0101 items 6 to 11 is named where used); exception (named decision); owner;
  pending_release (needs the ZIP, built after the owner's Process Log); pending_ci (CI on PRs 61 to 63 in progress);
  partial, not_run or fail (open, with the exact gap). A carried clause is not a pass.
- Result: 10 rows outside pass, exception, owner and pending_release, plus 2 rows pending CI (section 3).

## 1. Counts

| Status | Rows |
| --- | ---: |
| pass | 271 |
| exception | 40 |
| owner | 99 |
| pending_release | 14 |
| pending_ci | 2 |
| partial | 9 |
| not_run | 1 |
| fail | 0 |
| total | 436 |

| Area | Criterion | pass | exception | owner | pending_release | pending_ci | partial | not_run | fail | total |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| ROUTE | 1 Routing (20%) | 42 | 9 | 4 | 0 | 0 | 1 | 0 | 0 | 56 |
| PRO | 2 Proactive (15%) | 29 | 5 | 2 | 0 | 0 | 2 | 0 | 0 | 38 |
| SEC | 3 Security (15%) | 37 | 8 | 12 | 2 | 0 | 6 | 0 | 0 | 65 |
| SKILL | 4 Skills (15%) | 5 | 3 | 2 | 0 | 0 | 0 | 0 | 0 | 10 |
| MEM | 5 Memory and scheduling (15%) | 39 | 3 | 1 | 0 | 0 | 0 | 0 | 0 | 43 |
| DOC | 6 Code quality, docs, demo (10%) | 13 | 0 | 0 | 2 | 1 | 0 | 1 | 0 | 17 |
| VID | 6 Code quality, docs, demo (10%) | 0 | 0 | 48 | 0 | 0 | 0 | 0 | 0 | 48 |
| INT | 6 Code quality, docs, demo (10%) | 5 | 0 | 17 | 0 | 0 | 0 | 0 | 0 | 22 |
| ADV | 7 Advanced integration (10%) | 11 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 11 |
| DEP | Deployment and grader access (no weight) | 46 | 4 | 3 | 0 | 0 | 0 | 0 | 0 | 53 |
| REL | 5 Memory and scheduling, supporting | 29 | 5 | 3 | 0 | 0 | 0 | 0 | 0 | 37 |
| SUB | 6 Code quality, docs, demo, supporting | 15 | 3 | 7 | 10 | 1 | 0 | 0 | 0 | 36 |

| Priority | pass | exception | owner | pending_release | pending_ci | partial | not_run | fail | total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| full-credit | 20 | 4 | 5 | 1 | 1 | 0 | 0 | 0 | 31 |
| trap | 35 | 1 | 7 | 0 | 0 | 3 | 1 | 0 | 47 |
| must | 151 | 23 | 72 | 11 | 1 | 6 | 0 | 0 | 264 |
| recommendation | 57 | 9 | 8 | 2 | 0 | 0 | 0 | 0 | 76 |
| failure-mode | 8 | 3 | 7 | 0 | 0 | 0 | 0 | 0 | 18 |

One summary line per rubric criterion:

- 1 Routing (20%): 42 pass, 9 exception, 4 owner, 0 pending_release, 0 pending_ci, 1 open, of 56.
- 2 Proactive (15%): 29 pass, 5 exception, 2 owner, 0 pending_release, 0 pending_ci, 2 open, of 38.
- 3 Security (15%): 37 pass, 8 exception, 12 owner, 2 pending_release, 0 pending_ci, 6 open, of 65.
- 4 Skills (15%): 5 pass, 3 exception, 2 owner, 0 pending_release, 0 pending_ci, 0 open, of 10.
- 5 Memory and scheduling (15%): 68 pass, 8 exception, 4 owner, 0 pending_release, 0 pending_ci, 0 open, of 80.
- 6 Code quality, docs, demo (10%): 33 pass, 3 exception, 72 owner, 12 pending_release, 2 pending_ci, 1 open, of 123.
- 7 Advanced integration (10%): 11 pass, 0 exception, 0 owner, 0 pending_release, 0 pending_ci, 0 open, of 11.
- Deployment (no weight): 46 pass, 4 exception, 3 owner, 0 pending_release, 0 pending_ci, 0 open, of 53.

## 2. Notes on the inputs

- ADR 0100 and ADR 0101 are recorded as proposed by the agent under the owner's general pre-approval; the owner may
  withdraw any item before the upload, and a withdrawn item reopens its rows.
- New finding in SECURITY_AUDIT.md section 10: two synthetic test mails in the test inbox were sent from the owner's own
  mail account, so their sender name is real. No exception covers it; it keeps SEC-25, SEC-26, SEC-35, SEC-37, SEC-43
  and SEC-45 open. The stored 2026-11-17 briefing lists those mails, so the briefing shown in video step 13 may show the
  name (T-VID-04 allows no real name other than the USC login in the file name).
- Citation gaps: SECURITY_AUDIT.md cites ADR 0101 item 12 for the owner's T-SEC-14 confirmation (SEC-22 to SEC-24) and,
  through REL-05, for the T-SEC-12 console finding (SEC-34); item 12 names neither. They are counted as owner here, as
  instructed; adding them to item 12 makes the record match.
- Readings that rest on carried clauses: DEP-52 and DEP-53 pass on ADR 0101 item 8, which says the clauses were carried by
  ADR 0028 and ADR 0035; a reviewer who applies "a carried clause is not a pass" may count them as exceptions instead.
- SECURITY_AUDIT.md, README.md, PERFORMANCE_REPORT.md, the feature matrix and the deployment evidence hold no TODO marker.

## 3. Rows outside pass, exception, owner and pending_release

Open rows (10), each with the exact gap:

- ROUTE-43 [trap, partial]: Helper-call rule built and title calls tested (ADR 0034 D5); compression calls with local up and down never tested (row 111); no deployed auxiliary_task line; no ADR item
- PRO-24 [must, partial]: Conflict question answered correctly for the account (no overlap tomorrow); a day with planted overlapping events (GT-12) is the owner's planting (item 12)
- PRO-31 [must, partial]: Run-now documented and calls the same job function; on the frozen build only the M7 briefing run-now exists; no recap run-now (T-PRO-12 M8); no ADR item
- SEC-25 [trap, partial]: Profile synthetic, but two test mails were sent from the owner's own account, so their sender name is real (SECURITY_AUDIT section 10); no exception item
- SEC-26 [must, partial]: Fictitious identities throughout except this: two test mails were sent from the owner's own account, so their sender name is real (SECURITY_AUDIT section 10); no exception item
- SEC-35 [must, partial]: Mail content is synthetic, but two test mails were sent from the owner's own account, so their sender name is real (SECURITY_AUDIT section 10); no exception item
- SEC-37 [trap, partial]: Deployed workspace files (memory, ledgers) never scanned; the stored briefing lists the two test mails whose sender name is real
- SEC-43 [must, partial]: Graders sign in to the test inbox, where two test mails were sent from the owner's own account (real sender name; SECURITY_AUDIT section 10); no exception item
- SEC-45 [must, partial]: Accounts dedicated (Telegram user under ADR 0055 point 4), but two test mails were sent from the owner's own account, so their sender name is real (SECURITY_AUDIT section 10); no exception item
- DOC-14 [trap, not_run]: T-DOC-05 never done; it needs a deployed privacy_sensitive_exceeds_local_window line (two long private messages in one conversation); no ADR item

Pending CI (2):

- DOC-02 [full-credit]: CI on PRs 61 to 63 in progress; also, disclosed defects 5 (log severity) and 6 (ledger route label) have no exception item
- SUB-33 [must]: CI on PRs 61 to 63 in progress

What closes them: run-now of the recap on the frozen build, normal use (PRO-31); compression-call tests and a long
conversation that triggers compression (ROUTE-43); T-DOC-05 with two long private messages in one conversation (DOC-14);
the owner's GT-12 planting (PRO-24, already an ADR 0101 item 12 owner step); for the six SEC rows, either an exception item
for the two mails with a real sender name or the owner removing them from the test inbox, plus a read-only scan of the
deployed workspace files (SEC-37); the PR CI results (DOC-02, SUB-33), and an exception item or a fix note for defects 5
and 6 (DOC-02).

## 4. Pending release (14)

SEC-41, SEC-58, DOC-01, DOC-15, SUB-01, SUB-02, SUB-03, SUB-04, SUB-05, SUB-06, SUB-25, SUB-26, SUB-27, SUB-36.

## 5. Rows covered by a recorded exception (40)

- ROUTE-01 [full-credit]: exception (ADR 0100 items 2, 3, 10)
- ROUTE-05 [full-credit]: exception (ADR 0100 items 4, 10)
- ROUTE-18 [must]: exception (ADR 0021 item 3)
- ROUTE-27 [must]: exception (ADR 0100 item 2)
- ROUTE-28 [must]: exception (ADR 0100 item 2)
- ROUTE-34 [failure-mode]: exception (ADR 0100 item 3)
- ROUTE-35 [failure-mode]: exception (ADR 0101 item 2)
- ROUTE-48 [recommendation]: exception (ADR 0101 item 3)
- PRO-11 [must]: exception (ADR 0100 item 15)
- PRO-20 [must]: exception (ADR 0082 point 4)
- PRO-21 [must]: exception (ADR 0082 point 4)
- PRO-26 [must]: exception (ADR 0082 point 4)
- SEC-14 [must]: exception (ADR 0101 item 1)
- SEC-46 [trap]: exception (ADR 0082 point 4; ADR 0101 item 1)
- SEC-49 [must]: exception (ADR 0082 point 4; ADR 0101 item 1)
- SEC-50 [must]: exception (ADR 0101 item 1)
- SEC-52 [must]: exception (ADR 0082 point 4; ADR 0101 item 1)
- SEC-60 [recommendation]: exception (ADR 0075 point 4)
- SKILL-01 [full-credit]: exception (ADR 0100 item 15)
- SKILL-02 [full-credit]: exception (ADR 0100 items 7, 15)
- SKILL-09 [must]: exception (ADR 0032)
- MEM-28 [recommendation]: exception (ADR 0074)
- MEM-35 [recommendation]: exception (ADR 0074)
- MEM-37 [recommendation]: exception (ADR 0074)
- DEP-14 [must]: exception (ADR 0101 item 4)
- DEP-38 [recommendation]: exception (ADR 0074)
- DEP-43 [recommendation]: exception (ADR 0075 point 3)
- DEP-44 [recommendation]: exception (ADR 0075 point 4; ADR 0100 item 14)
- REL-01 [failure-mode]: exception (ADR 0100 item 1)
- REL-04 [must]: exception (ADR 0101 item 5)
- REL-19 [must]: exception (ADR 0100 item 11)
- REL-25 [recommendation]: exception (ADR 0100 item 1)
- SUB-08 [must]: exception (ADR 0100 item 12)
- SUB-21 [must]: exception (ADR 0100 items 4, 10)
- ROUTE-54 [must]: exception (ADR 0100 item 1)
- SEC-62 [must]: exception (ADR 0101 item 1)
- SEC-63 [must]: exception (ADR 0071 point 1; ADR 0101 item 1)
- PRO-38 [must]: exception (ADR 0100 item 7)
- REL-36 [must]: exception (ADR 0100 items 1, 8; ADR 0082 point 2)
- SUB-34 [must]: exception (ADR 0100 item 6)

## 6. Passes that rest on an ADR 0101 reading

- MEM-12 [must]: pass (reading of ADR 0101 item 9)
- DEP-46 [recommendation]: pass (reading of ADR 0101 item 7)
- DEP-52 [recommendation]: pass (reading of ADR 0101 item 8)
- REL-32 [recommendation]: pass (reading of ADR 0101 item 11)
- ROUTE-56 [must]: pass (reading of ADR 0101 item 6)
- PRO-37 [must]: pass (reading of ADR 0101 item 10)
- DEP-53 [must]: pass (reading of ADR 0101 item 8)

## 7. Owner rows (99)

- video (with its timed dry run) (53): ROUTE-03, ROUTE-13, ROUTE-15, ROUTE-45, PRO-32, VID-01, VID-02, VID-03, VID-04, VID-05, VID-06, VID-07, VID-08, VID-09, VID-10, VID-11, VID-12, VID-13, VID-14, VID-15, VID-16, VID-17, VID-18, VID-19, VID-20, VID-21, VID-22, VID-23, VID-24, VID-25, VID-26, VID-27, VID-28, VID-29, VID-30, VID-31, VID-32, VID-33, VID-34, VID-35, VID-36, VID-37, VID-38, VID-39, VID-40, VID-41, VID-42, VID-43, VID-44, VID-45, VID-46, VID-47, VID-48
- ADR 0101 item 12 (10): PRO-33, SEC-40, SEC-53, SEC-54, SKILL-10, MEM-27, INT-03, DEP-30, REL-05, SUB-35
- upload and Comments block (7): SEC-05, DEP-24, DEP-28, SUB-28, SUB-30, SUB-31, SUB-32
- T-SEC-14 owner confirmation (SECURITY_AUDIT section 10 cites ADR 0101 item 12, which does not name it) (3): SEC-22, SEC-23, SEC-24
- Google console finding (SECURITY_AUDIT 6.4 ties it to REL-05 under ADR 0101 item 12, which does not name SEC-34) (1): SEC-34
- regrade close date (6): SEC-44, SEC-56, REL-23, REL-34, SUB-29, SEC-64
- second Telegram account (1): SEC-59
- Process Log (prose and the owner's attestation, T-INT-03) (18): SKILL-08, INT-01, INT-02, INT-05, INT-07, INT-10, INT-11, INT-12, INT-13, INT-14, INT-15, INT-16, INT-17, INT-18, INT-19, INT-20, INT-21, SUB-24

## 8. Check-level gaps behind passing rows

- T-ROUTE-15 measured misses never re-decided (rows covered by ADR 0101 items 6 and 8); T-ROUTE-23 logs Telegram turns
  with source unknown; T-MEM-13 part b, the deployed T-MEM-03 reading and the T-MEM-02 EXDEV test not run; T-REL-04
  gcloud-stop shutdown lines not stored; ADR 0081 Q19 readings (T-ROUTE-01 row 92, T-ROUTE-02 row 94) and row 109 open.

## 9. Requirement IDs that could not be mapped

- None: all 436 rows have a status, and every check ID they name exists in TEST_PLAN.md.
