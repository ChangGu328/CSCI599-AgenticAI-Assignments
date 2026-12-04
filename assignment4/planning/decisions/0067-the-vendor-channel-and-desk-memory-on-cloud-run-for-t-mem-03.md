# ADR 0067: The Vendor Channel and Desk Memory on Cloud Run for T-MEM-03

- Captured at (UTC): 2026-12-02T09:01:23Z
- Status: accepted; items 1 to 5 and 8 the owner's decision, items 6 and 7
  agent decisions under that approval.
- Milestone: M8 (check T-MEM-03).
- Source: [owner's answer](../prompts/2026-12-02T083614Z-owner-approves-t-mem-03-as-recommended.md);
  ADR 0014; ADR 0091 item 10; ADR 0092 item 5; ADR 0095; ADR 0073 item 11;
  ADR 0107. The number comes from the coordinating session, because M8's range
  0101 to 0110 is used up.

## Context

T-MEM-03 asks for a fact written in session 1 to change the plan of another
case in session 2 after new revisions of desk and gate are deployed, on the
deployed topology. In the three development sequences of the drill
(dev-s01, dev-s03, dev-s04), the session-1 fact comes from the vendor's reply
over A2A, which code accepts and the controller's approval writes as a trusted
fact. The cloud deploy of M3 and M6 wires no A2A link: counterparty is private
with no caller, desk has no vendor base URL, there is no vendor token on Cloud
Run and counterparty has no model key. ADR 0095 placed the Cloud Run timing of
the vendor turn at M10 (T-A2A-17), because M7 did not deploy. ADR 0092 item 5
named one Secret Manager secret per vendor on Cloud Run, and ADR 0091 item 10
named counterparty's own key secrets.

desk loads the pinned embedder in process, shared by M5's search and M8's
recall; ADR 0073 item 11 measured a peak of 468 MiB in the Compose container,
and the deployed desk had 512 MiB (ADR 0107 named the risk). The deployed
database holds the M6 schema, which the migration job refuses for the M8
memory triggers (deploy/migrate.py, REQUIRED_TRIGGERS).

## Decision

1. The A2A link is wired on Cloud Run at M8: desk is granted the invoker role
   on counterparty and is its only caller; desk gets `A4_VENDOR_BASE_URL` set
   to counterparty's URL, and counterparty gets `A4_PUBLIC_BASE_URL` set to its
   own URL, so its agent cards carry the https address desk compares them with;
   the URL-update step of the deploy covers counterparty. ADR 0095 stands for
   T-A2A-17, which still times the vendor turn on the release candidate.
2. The vendor tokens on Cloud Run live in one generated Secret Manager secret,
   `csci599-a4-vendor-tokens`, whose value has the format of the Compose token
   file: one `A4_VENDOR_TOKEN_<vendor code>=<token>` line per vendor of the
   development world, each token a random value of its own made by the deploy
   and passed only on standard input. It is mounted as a file on desk and
   counterparty, and `A4_VENDOR_TOKEN_FILE` names it. This replaces the one
   secret per vendor of ADR 0092 item 5 for the deployed topology; the
   per-vendor variables stay readable by both services.
3. counterparty reads the owner's existing model key secrets, the same two that
   desk reads, and is deployed without them under `--no-model-keys` like desk.
   This replaces "counterparty's own key secrets" of ADR 0091 item 10 for the
   deployed topology; the routes stay as that item names them.
4. desk runs with 1 GiB of memory, set per service in the deploy code; gate and
   counterparty keep 512 MiB.
5. The deploy of the M8 build runs with `--case-wiring agent
   --recreate-database`: the migration job drops and rebuilds the deployed
   countersign database, which holds only rebuildable development data.
6. A memory report mode of the migration job, `deploy.db_report memory --case
   ID` as eval_ro, prints what the T-MEM-01 drill reads of one case (status,
   threads, plan shapes with their memory references, the case's trusted facts
   with their decision and payment, the recall events' references, the remote
   task and live call counts); any string that is not an id, a date or a code
   is printed as a digest marker, never as text.
7. The T-MEM-03 drill keeps the twin method of T-MEM-01: each trial recreates
   the database before the twin case and again before session 1, so the
   session-2 invoice is never judged a duplicate of the twin's.
8. The owner runs the drill in their own terminal, typing the sign-in
   passwords at getpass; its model ceiling is USD 0.60.

## Alternatives

- Deferring T-MEM-03 to the merged M9 or M10 deploy: one redeploy of the
  shared environment instead of two, but the M8 acceptance would carry an
  unpassed exit check.
- One secret per vendor (ADR 0092 item 5): 31 secrets at about USD 1.9 a month
  against one at about USD 0.06, with no gain in isolation for one deploy.
- A one-off `gcloud run services update --memory=1Gi`: the next deploy would
  reset desk to 512 MiB.
- Running the twin first on the same database without a reset: the session-2
  invoice number would already be known when session 2 uploads it.

## Consequences

- Grading risk: low for the mechanism; medium for the outcome, because the A2A
  link has never run on Cloud Run and T-MEM-03 needs 3 of 3 trials. A failed
  round is quoted again before it reruns.
- Technical risk: medium. The secret file mount, the card URL behind Cloud
  Run's front end and a blocking vendor turn under request-based CPU have no
  live evidence yet; the deploy also moves the shared environment from the M6
  build to the M8 build, so the M3 and M6 live results stay valid as recorded
  on their builds but cannot be reproduced on the new one.
- The comments of `src/counterparty/tokens.py` and `deploy/local_secrets.py`
  that name one secret per vendor on Cloud Run are corrected to this record.
