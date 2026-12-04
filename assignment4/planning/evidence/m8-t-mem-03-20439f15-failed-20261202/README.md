# T-MEM-03, First Round on the Deployed Topology: Failed, 2026-12-02

The owner ran `python -m deploy.cloud.live memory` (ceiling USD 0.60) on the
deploy of 20439f15 recorded in `../m8-deploy-record-20261202b.json`, under the
approval of `../../prompts/2026-12-02T083614Z-owner-approves-t-mem-03-as-recommended.md`.

- `t-mem-03.json`: the drill's own record. Trial 1 (dev-s01) failed and the
  drill stopped, since 3 of 3 could no longer pass: session 1 parked with
  `budget_exhausted` and wrote no fact. Estimated cost USD 0.0088972; no marker
  revision was deployed, so nothing was restored.
- `vendor-verdicts.json`: one read-only execution of the migration image as
  eval_ro (script `vendor_diag.py.txt`, passed as its arguments), approved in
  `../../prompts/2026-12-03T025137Z-owner-approves-a-read-of-desk-verdicts-on-cloud.md`.
  It prints codes, ids and numbers only; any other text would be a digest.
  The twin's rows were gone, because the drill rebuilds the database before
  session 1.

## What the rows show

In session 1 the vendor V022 (persona `stubborn`) answered in one A2A task:
it asked a question, desk answered it from the ledger, and the task completed.
The vendor's record facts were right: found, delivery note DN-76449986, item
4823051, 15 units per pack (the factor the sequence expects). desk's reply
reader read the vendor's words as `unclear`, so code refused the facts with
"the vendor's reply reads as unclear"; the step's postcondition
`vendor_reply_received` failed and the revision budget ran out.

The A2A link itself worked on Cloud Run: every card fetch and A2A request
returned 200. In the local T-MEM-01 run that passed, the same stubborn persona
wrote replies of the same shape, curt and asking for references, which the
reader read as `confirms`. The reader is given only the vendor's words, not
what desk asked.
