# ADR 0102: Last Items of the Final Rubric Audit

- Captured at (UTC): 2026-11-18T01:47:59Z (clock).
- Status: proposed by the agent under the owner's general pre-approval, like
  ADR 0100 and ADR 0101. Each deviation is a disclosed exception, not a pass;
  the owner may withdraw any item before the upload.
- Relevant milestone: M10 (final rubric audit, T-SUB-07).
- Source: the final audit of 2026-11-18
  (`planning/evidence/m10-rubric-audit-20261118.json`).
- Decision ID: ADR-0102. Adds to ADR 0100 and ADR 0101.

## Decision

1. Owner-sent test mails (SEC-25, SEC-26, SEC-35, SEC-37, SEC-43, SEC-45):
   two synthetic test mails in the test inbox were sent from the owner's own
   mail account, so the sender's real name appears in the inbox, in the stored
   briefings of the deliveries ledgers and in the Hermes session history of
   the deployed workspace; the owner's known address and login do not
   (`planning/evidence/m10-privacy-and-identity-checks-20261118.json`). The
   content is synthetic, the bucket is private, and neither the repository nor
   the ZIP holds the name. The owner archives the two mails before the video;
   the stored history stays, because editing the agent's state during grading
   is an operator change. Exception.
2. Disclosed defects 5 (job_run lines at severity ERROR) and 6 (the activity
   ledger labels locally served turns as cloud) stand for DOC-02; they cannot
   change on the frozen build. Exception.
3. ROUTE-43: the compression-call tests of judging row 111 were not written,
   and no helper call (`auxiliary_task`) appears in the instance's routing log.
   Exception.
4. DEP-52 and DEP-53 are counted as exceptions (strict reading): their clauses
   were carried by ADR 0028 and ADR 0035, not met.
5. Owner items, added to ADR 0101 item 12: SEC-22 to SEC-24 (the owner's
   confirmation of the account inventory, T-SEC-14), SEC-34 (the OAuth
   verification finding, T-SEC-12), PRO-31 (the recap run-now, which the
   video's step 15 provides), and the rest of PRO-24 (the GT-12 planting).

Evidence that closed rows since ADR 0101: DOC-14 and T-DOC-05, a private
request beyond the local window logged as
`privacy_sensitive_exceeds_local_window` and served by the cloud (same file).

## Alternatives

- Ask the owner to send new test mails from a synthetic account: not possible;
  no second test account exists (ADR 0082 point 4).

## Consequences

- Grading risk: as in ADR 0100.
- Technical risk: none added.
- Cost: none.
