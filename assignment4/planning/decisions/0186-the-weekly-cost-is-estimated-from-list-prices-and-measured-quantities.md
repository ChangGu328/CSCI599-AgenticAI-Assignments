# ADR 0186: The Weekly Cost Is Estimated from List Prices and Measured Quantities

- Captured at (UTC): 2026-12-09T09:55:00Z
- Status: accepted. The owner chose estimated prices in place of the billing
  export (prompt record 2026-12-09T094700Z); the method below is the agent's
  recommendation, adopted under the owner's pre-approval (prompt records
  2026-12-08T033305Z and 2026-12-09T094300Z).
- Milestone: M11 (check T-GATE-58).
- Source: `planning/TEST_PLAN.md` row T-GATE-58; `scripts/weekly_cost.py`
  (built for the billing export); the M3 deployment event
  20261125T064351486926Z-change-407cbbd44a; `planning/evidence/m0-verified-facts-20261119.json`
  and `planning/evidence/m0-cloud-sql-facts-20261119.json` (list prices read
  from the pricing pages on 2026-11-19); the Cloud Billing Catalog API;
  Cloud Monitoring.

## Context

T-GATE-58 asks for the deployment cost per week as line items from a billing
window of at least seven days that starts with the M3 deployment. Cloud SQL
must run throughout, model API spend is its own line, and any estimate shows
its unit price and quantity. Its method names the billing report exported for
the window, and `scripts/weekly_cost.py` reads that export.

The owner will not export the billing report and asked for estimated prices
instead.

## Decision

1. Window. The window starts at the M3 deployment event,
   2026-11-25T06:43:51Z. It ends at 2026-12-09T08:00:00Z, the end of
   2026-12-08 in US Pacific time. That is 14.05 days, at least seven.
2. Measured quantities. These come from Cloud Monitoring over the window.
   The record names each metric and its aggregation:
   - Cloud Run billable instance time and request count, per service;
   - Cloud Run billable instance time, per job;
   - Cloud Logging bytes ingested;
   - Cloud SQL `database/up`, the mean over the window. This is the evidence
     that Cloud SQL ran throughout.
3. Quantities read from the configuration when the record is computed:
   - CPU and memory limits of each service and job;
   - the Cloud SQL tier, disk size, disk type and backup setting;
   - the enabled secret versions;
   - the scheduler jobs;
   - the Artifact Registry storage size;
   - the uptime checks.

   Storage figures and counts are taken as constant over the window, which
   overstates them for the earlier days.
4. Prices.
   - List prices come from the Cloud Billing Catalog API, read when the
     record is computed: USD, us-central1 or global SKUs. Each line names
     its SKU description, unit price, unit and quantity.
   - Each free tier is its own line, with its source:
     - the tier start amounts of the catalog;
     - for the Cloud Run request-based services, the monthly free tier in
       the M0 verified facts.
   - The weekly figure is given gross and net of free tiers, because a free
     tier belongs to the billing account, not to this project.
5. Weekly figure: the window figure times 7, divided by the window's days.
6. Model API spend. This is its own line at list price, from the deployed
   system's telemetry during the campaign.
   - It is split by route (the Claude primary and the Gemini fallback) using
     the route diagnostic taken before the development world reload.
   - It states the period it covers. Deployed model calls before
     2026-12-08T16:14Z are not measured, because the held-out world load
     rebuilt the telemetry tables.
   - The weekly model figure is the campaign period's rate times 7,
     labelled as campaign load.
7. Labels and record.
   - The record is labelled an estimate, not a bill.
   - It states that T-GATE-58's billing-export method was not followed, and
     why.
   - A new script, `scripts/weekly_cost_estimate.py`, gathers the quantities
     and computes the record: schema a4-weekly-cost-estimate/1, kept in
     `planning/evidence/`.
   - The project id, the project number and account names are never written.
   - `scripts/weekly_cost.py` is not used for this record.

## Alternatives

- Wait for the billing export. The owner declined it.
- Leave T-GATE-58 open. Rejected: the estimate gives every line the check
  asks for, each with its unit price and quantity, which the check's own pass
  condition allows for an estimate.

## Consequences

- Grading risk: the check's method is not the one followed. The record and
  the report say so, and every figure can be recomputed from its unit price
  and quantity.
- Technical risk:
  - Request-based Cloud Run billing rounds each request's time up, so the
    measured billable time is close to the billed time but not equal to it.
  - Taxes, credits and discounts are not included.
