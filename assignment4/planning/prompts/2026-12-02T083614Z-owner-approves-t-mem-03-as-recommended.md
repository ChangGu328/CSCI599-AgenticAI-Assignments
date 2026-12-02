# The Owner Approves T-MEM-03 as Recommended

- Captured at (UTC): 2026-12-02T08:36:14Z
- Source: project owner, a button answer in the M8 session.
- Capture mode: verbatim; the owner chose a button whose label is English. The
  message above the button, written by the agent in Chinese, is translated.
- Capture note: the answer arrived shortly before this clock reading.
- Milestone: M8 (check T-MEM-03).
- Authority: explicit owner decision.
- Working branch: `a4/m8-vendor-wiring` at `4b66e7ce`.

## Translated request

The question: "Do T-MEM-03 as recommended (M8 deploy, A2A cloud wiring, desk
1 GiB)?" The buttons were "Yes, as recommended" and "Defer to M9/M10". The
owner's answer, verbatim: "Yes, as recommended".

The message above the question said, translated:

1. The deployed services run the M6 build. The M8 deploy must use
   `--recreate-database`, which deletes the deployed development data,
   including the rows that M6's T-HITL-08 left (their evidence is in the
   repository). Cloud Build and the new revisions cost under about USD 0.50.
2. The cloud deploy does not yet wire M7's A2A channel (ADR 0095 placed that
   at M10), and session 1's fact comes from the vendor's A2A reply, so T-MEM-03
   cannot pass without it. Needed: desk gets the right to invoke counterparty;
   each side is given the other's address; counterparty uses the owner's
   existing model key secrets; vendor tokens are generated into Secret Manager.
   Recommended: one secret for the 31 vendors, mounted as a file (about USD
   0.06 a month, a new decision record); the alternative is one secret per
   vendor (about USD 1.9 a month).
3. desk gets 1 GiB of memory of its own in the deploy code (request-based
   billing, the cost barely changes).
4. The twin: each trial recreates the database before the twin case and again
   before session 1, so that the invoice number is not judged a duplicate.
5. The drill: the agent writes the script and its offline tests; the owner runs
   one command in their own terminal and types the test users' passwords at
   getpass; 9 cases, model cost about USD 0.05 to 0.30, ceiling USD 0.60, about
   1 to 3 hours.

Recommended: finish T-MEM-03 at M8, because it is an M8 exit check (grading
risk low); technical risk: A2A has never run on Cloud Run, so several rounds
may be needed, each quoted again. The owner's drill waits until the T-MEM-01
problem is found and fixed.

## Agent interpretation

- Approved: the code changes of items 2 to 5 (the vendor tokens in one
  generated secret mounted as a file, counterparty on the owner's existing
  model key secrets); one live deploy of the M8 build from a clean committed
  tree with `--case-wiring agent --recreate-database`, under about USD 0.50;
  the migration-job executions the drill needs (database recreates and rows
  reports, about a cent each); the owner-run drill with a model ceiling of USD
  0.60.
- A new decision record covers the A2A cloud wiring, desk's memory and the
  twin method; its number comes from the coordinating session, because M8's
  range 0101 to 0110 is used up.

Not granted: a second paid deploy or drill round beyond these estimates
without a new quote, deleting any cloud resource other than the database the
job recreates, a push, a tag push, a pull request or a merge.
