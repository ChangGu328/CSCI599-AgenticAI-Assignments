"""Infrastructure of the M11 campaign that is neither the harness nor the application.

- compose_rc: the local Docker Compose runtime of BASE and the ablations ABL-PLAN, ABL-RAG, ABL-MEM and ABL-A2A on
  the release-candidate images, pulled by digest, with the evaluation image of desk and its test-only wiring.
- reset: the batch resets of test-set specification 13.4, which restore the ledger, case, approval, memory and
  limit-counter state and keep the telemetry.
- DEPLOYED_RESET.md: the design (not built, not run) of the same full reset on the deployed Cloud SQL database.

Nothing here edits src/, db/ or deploy/: after the release-candidate tag a change there counts as a fix (check
T-GATE-56). Both modules reuse those packages by import only.
"""
