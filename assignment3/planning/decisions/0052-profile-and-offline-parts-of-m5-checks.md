# ADR 0052: Synthetic Profile, and Which Parts of the M5 Checks Are Offline

- Captured at (UTC): 2026-11-13T08:07:59Z
- Status: proposed. The file layout and the scan rules are an agent design.
  The split of T-MEM-05, T-MEM-07 and T-SEC-14 into an M5 part and a later
  part is an agent reading that the owner has not confirmed. No pass
  criterion is changed.
- Relevant milestone: M5, M8, M10.
- Source: [M5 session brief](../prompts/2026-11-12T040232Z-m5-session-brief-from-coordinating-session.md);
  `planning/evidence/m5-offline-checks-20261113.json`.
- Decision ID: D52.

## Context

Three M5 exit checks have a criterion that an offline work unit cannot meet
in full. T-MEM-05 and T-MEM-07 list the modes "review, deployed" and
"offline, deployed" for milestones M5 and M8 with one unsplit criterion.
T-SEC-14 has an offline scan and a review of the accounts. The earlier audit
asked for a recorded decision on what M5 has to show.

## Decision (proposed)

1. Profile files live in `profile/`: `SOUL.md`, `memories/USER.md`,
   `memories/MEMORY.md`, `PROBES.md` and a README. Every person, institute,
   town and project in them is invented. They are the files that go into the
   Personalization Profile deliverable.
2. Each memory file is one entry. A Hermes memory file separates entries with
   a non-ASCII character, and the repository is ASCII only (ADR 0025). With
   one entry the repository file is byte for byte the file Hermes reads.
3. `python -m a3_state seed` copies each profile file into the home only
   where the file is absent, after the restore and before the gateway starts.
   A learned memory file is never replaced.
4. The profile says that no hardware-accommodation note is needed, because
   the laptop ran Gemma 4 E2B in the M1 checks. OPEN: requirement ROUTE-30
   asks the owner to confirm this.
5. Reading of the M5 part of each check:

   | Check | Shown in M5 | Left for a later milestone |
   | --- | --- | --- |
   | T-MEM-05 | Files exist, are specific and fictitious, hold 0 real identifiers and stay inside the Hermes size limits; 3 probes are written with the phrase that supports each answer | 3 of 3 probes answered by the deployed agent (M8) |
   | T-MEM-07 | A memory record carries the source platform (ADR 0051), shown with a fake plugin context | Fact told on Telegram recalled in the web UI with Telegram named; startup log with the plugins and exactly 1 home path (M8, M7) |
   | T-SEC-14 | The scan in `tests/test_synthetic_data.py` finds 0 matches; `planning/ACCOUNT_INVENTORY.md` lists the accounts by role | The owner's confirmations in the inventory; the mailbox and calendar seeds, which M6 writes; the repeat at M10 |

6. Scan rules: a mail address outside the reserved example domains; an
   address at the university domain or at a personal mail provider; a phone
   number shape outside the fictional range; a home-directory path; and the
   login name of whoever runs the test.
7. The login-name rule runs only in a development checkout. In a standalone
   copy the login belongs to someone else and could equal an ordinary word.
8. Three recorded exceptions, all for the login-name rule and all immutable
   evidence files that quote the address of the public skill repository,
   which the rubric requires to be public (ADR 0008).

## Alternatives

- Several entries per memory file with an installer that inserts the
  delimiter. Rejected: the delivered file would differ from the live file.
- Mark T-MEM-05 and T-MEM-07 as not started until M8. Rejected: the offline
  parts are real work with evidence, and the ledger should show them.
- Run the login-name rule everywhere. Rejected: a grader's login could fail
  the suite for a reason unrelated to the submission.

## Consequences

- Grading risk: M5 cannot honestly be called complete on T-MEM-05, T-MEM-07
  and T-SEC-14 until the owner accepts the split in point 5 or the deployed
  parts pass. A deferred part is not a passed part.
- Grading risk: the inventory has open rows. The Telegram user account is not
  decided. The records call the ChatGPT sign-in the owner's existing account
  on an education plan, which may conflict with the rule that every connected
  account is a throwaway class account. The two Telegram bots are not
  recorded as dedicated. The owner has not yet stated that no personal or
  university mailbox or calendar is connected.
- Grading risk: "real names" is not automated beyond the login name. Whether
  an invented profile name belongs to a real person is a review item.
- Technical risk: the scan walks untracked files too. A local `.env` that
  holds the address of the test mailbox would fail the suite on the owner's
  machine. That is intended, and the fix is to keep such a file outside the
  assignment directory.
