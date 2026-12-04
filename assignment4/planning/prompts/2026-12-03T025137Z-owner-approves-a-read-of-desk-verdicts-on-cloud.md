# The Owner Approves a Read of Desk's Vendor Verdicts on Cloud Run

- Captured at (UTC): 2026-12-03T02:51:37Z
- Source: project owner, a button answer in the M8 session.
- Capture mode: verbatim; the owner chose a button whose label is English. The
  message above the button, written by the agent in Chinese, is translated.
- Capture note: the answer arrived shortly before this clock reading.
- Milestone: M8 (check T-MEM-03).
- Authority: explicit owner decision.
- Working branch: `a4/m8-vendor-wiring` at `20439f15`.

## Translated request

The question: "Run the one read-only migration-job execution to read desk's
verdicts (under USD 0.01)?" The buttons were "Yes, run the read" and "Not
now". The owner's answer, verbatim: "Yes, run the read".

The message above the question said, translated:

1. The owner ran the T-MEM-03 drill on the deploy of 20439f15. Trial 1
   (dev-s01) failed and the drill stopped: session 1 parked with
   budget_exhausted because desk did not count the vendor's reply as received,
   so no fact was written. Estimated spend about USD 0.009; no marker revision
   was deployed, so nothing needed restoring.
2. The A2A requests between desk and counterparty all returned 200 on Cloud
   Run, so the link works; the symptom matches the first local T-MEM-01 drill,
   whose cause was not established.
3. Why desk refused the reply is stored only in the deployed table
   cases.vendor_evidence, which the deployed memory report does not read.
4. Proposed: one execution of the existing migration image with a one-off
   read-only script, as eval_ro, printing for the session-1 case and the twin
   desk's verdicts and reasons, the vendor agent's tool and model call
   outcomes and desk's model call outcomes; only codes, ids and numbers, any
   other text as a digest, never the vendor's words. Under USD 0.01; it
   changes no row and needs no undo.
5. After the cause is known, a fix and a rerun would be quoted again (about one
   redeploy under USD 0.50 and one drill round with a model ceiling of USD
   0.60).

## Agent interpretation

- Approved: one execution of the deployed migration job with the one-off
  read-only script overriding its arguments, and the Cloud Logging reads of its
  output.
- Not granted: a redeploy, a new drill round, any change to the deployed
  database or services, a push, a pull request or a merge.
