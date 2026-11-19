# ADR 0101: Further Deviations and Evidence Readings for the Final Rubric Audit

- Captured at (UTC): 2026-11-18T01:34:32Z (clock).
- Status: proposed by the agent under the owner's general pre-approval of all
  operations and adoption of the agent's recommendations, like ADR 0100. Each
  deviation is a disclosed exception, not a pass. The owner may withdraw any
  item before the upload.
- Relevant milestones: M8, M10 (final rubric audit, T-SUB-07).
- Source: the final audit of 2026-11-18
  (`planning/evidence/m10-rubric-audit-20261118.json`), which found rows
  outside pass, exception and owner, and three citation gaps.
- Decision ID: ADR-0101. Adds to ADR 0100; changes no earlier decision.

## Decision

Deviations (not fixable on the frozen build or after the window):

1. Security cases not run on the deployed build after the window: T-SEC-05
   cases B-3 to B-7 and the positive control B-C (they need the owner on
   Telegram or a mailbox check), T-SEC-06 cases I-1 to I-6 with GT-03 and
   GT-04 (no second test sender, ADR 0082 point 4), the instance part of
   T-SEC-08 (a replaced Google token used with 0 restarts), and T-SEC-13 (a
   non-granted device or port refused, and the tailnet policy review). The
   offline and laptop results stand in `SECURITY_AUDIT.md` section 7.
2. ROUTE-35 and the deployed T-ROUTE-19 trials (Ollama stopped and started
   ten times): not run, because quitting Ollama with the laptop on the tailnet
   triggers known defect 17 (the local path stays down until the next boot).
   The detection was measured once: local_model was marked down 21 s after the
   quit in fault cell F01-R (`planning/evidence/m8-drills-20261118.json`).
3. ROUTE-48: the router's health judgment uses the proxied `/api/tags` with
   the configured model through the tailnet (`src/a3_supervisor/tailnet.py`),
   but no periodic real inference; adding it is a code change.
4. DEP-14: the check of Google's region documentation before deploying was not
   recorded.
5. REL-04: no Google token refresh and no token-age line was logged
   (`googleTokenCreated` is null in every heartbeat); Google stayed ok in all
   2854 heartbeats of the window, and calendar and mail calls worked through
   the window and after every restart, so refresh worked without a record.

Evidence readings (rows covered by stored evidence or an earlier decision):

6. ROUTE-56: decided by ADR 0020; the model was switched to
   `gemma4:e2b-mlx` before any evidence was collected.
7. DEP-46: the state design is a single writer through the Cloud Storage API
   with the bucket attached read-only (ADR 0050 point 10; ADR 0070 point 9),
   not a writable mount; the design choice replaces the mount options of this
   row.
8. DEP-52 and DEP-53: process-order rows of M1, carried by ADR 0028 and ADR
   0035.
9. MEM-12: a learned preference was written to the workspace memory by the
   memory tool and honored in a new conversation in both laptop states, then
   removed from `memories/MEMORY.md` and `memories/USER.md` (grader task
   GT-22, `planning/evidence/m8-grader-tasks-20261117.json`); a preference
   across a restart was not run, while a taught fact was recalled after
   restarts (`planning/evidence/m8-drills-20261118.json`).
10. PRO-37: the six features are implemented and ran in the window
    (`feature-matrix/README.md`); their deployed acceptance checks are partly
    met as recorded there and in ADR 0100.
11. REL-32: the instance has its own ChatGPT sign-in secret, separate from the
    laptop's; cloud turns succeeded after the 16 planned restarts of the window
    and after the drill restarts (`cloud_signin` ok;
    `planning/evidence/m8-drills-20261118.json`).

Owner items (open until the owner acts; not exceptions):

12. GT-01, GT-02 and GT-12 (calendar plantings) and the Telegram half of GT-18;
    MEM-27 (one Telegram message for the cross-channel memory test); DEP-30 (a
    browser run with the key); SEC-40, SEC-53 and SEC-54 (a root `lsof`
    capture and the tailnet policy export); REL-05 (the consent-screen status);
    SKILL-10 and INT-03 (the rulings NEW-D, NEW-A and NEW-H); and the items of
    ADR 0100 item 16.

## Alternatives

- Fix and redeploy: rejected, as in ADR 0100.

## Consequences

- Grading risk: as in ADR 0100; each deviation can cost points on its row.
- Technical risk: none added.
- Cost: none.
