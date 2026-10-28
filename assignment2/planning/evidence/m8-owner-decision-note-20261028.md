# M8 Decision Note for the Owner (Proposals, Not Decisions)

- Written: 2026-10-28 (UTC) by the M8 preparation session, for the coordinator to put
  to the owner. Nothing here is decided; each item needs the owner's answer, which is
  then recorded as a prompt and an ADR in the 0080 to 0089 range.
- Context: ADR 0081 (deployment design). The defaults in `deploy/service.env` follow
  the recommendations below, so `deploy.sh` needs only an environment override if the
  owner chooses differently.
- Prices: Cloud Run's published instance-based rates for us-central1 (a Tier 1 region),
  read from the official documentation on 2026-10-28: USD 0.000018 per vCPU-second and
  USD 0.000002 per GiB-second, with a monthly free tier of 240,000 vCPU-seconds and
  450,000 GiB-seconds. The tier and rates of us-west2 were not confirmed (the pricing
  page did not render); if us-west2 is Tier 2, every figure below is somewhat higher.
  The owner can check the Pricing Calculator or the first bill. LLM figures use
  `src/llm/pricing.py` (verified 2026-10-25) and the measured M4 and M5 turn costs.

## 1. Memory: 1 GiB or 2 GiB

- Facts: about 600 MiB idle with the SDKs loaded (M7). Cloud Run's writable filesystem
  is memory, and Chroma rewrites its 161 MB `chroma.sqlite3` on read, which may copy the
  whole file into memory (audit G33). Ten concurrent streams add more.
- 1 GiB: the handout's value; little headroom (roughly 850 to 950 MiB before ten
  streams). Risk: an out-of-memory restart drops every stream on that instance, which a
  grader sees as a failed request (deployment partial credit).
- 2 GiB: about 2x headroom. Cost: one more GiB only while an instance runs; with
  scale-to-zero this is cents per month (well inside the free tier at grading traffic);
  with one minimum instance, about USD 0.17 per day more.
- **Recommendation: 2 GiB**, then read the peak from the service's memory-utilization
  metric after the live concurrency and cold-start runs, and record it.

## 2. CPU allocation: request-based (default) or instance-based

- Facts: the app's warm-up (opening the index, Tavily discovery) runs after startup.
  With request-based CPU, CPU is allocated only during requests, so the warm-up can
  stall after the page load and the grader's first question pays for it; a Tavily
  discovery that times out blocks web search for 60 s (audit G40, G72, G75: up to 3 to
  5 points of MCP or deployment if it lands in a grader's test).
- Instance-based (`--no-cpu-throttling`): CPU for the whole instance life, billed for
  that whole life, including up to 15 idle minutes after the last request. Cost with
  minimum 0: at most about USD 0.02 per wake-up (900 s x 1 vCPU and 2 GiB), so about
  USD 2 for 100 separate grader visits, mostly inside the free tier.
- Request-based: the cheapest; the warm-up risk stays unless the app gains the
  readiness hook (ADR 0081, 8.3) or M6's fix for the 60 s block.
- **Recommendation: instance-based**, with startup CPU boost on.

## 3. Minimum instances during the grading window

- Minimum 0 (the handout's value): the first visit after idle is a cold start, which
  the app must survive (it is graded: "handles cold-start behavior without request
  failure"); T-LIVE-06 measures it.
- Minimum 1: no cold start for most graders, and the warm-up is done before they
  arrive. Cost with instance-based CPU, 1 vCPU and 2 GiB: about USD 1.90 per day
  (about USD 57 for 30 days before the free tier, about USD 52 after it); with 1 GiB
  about USD 1.73 per day. Minimum instances are best effort: Cloud Run may still restart
  them, so cold-start handling is still needed.
- Interaction: an uptime check (item 7) that calls `/health` every 15 minutes keeps an
  instance alive almost all the time, so with instance-based CPU it costs about the
  same as minimum 1. With a 60-minute period, about a quarter of that.
- **Recommendation: minimum 0 for M8 acceptance** (so the cold-start checks are real),
  then the owner chooses for the window: minimum 1 (about USD 2 per day, the lowest
  risk) or minimum 0 with a daily smoke run (cents). This is a cost decision only the
  owner can make; the setting can change later without a rebuild.

## 4. Execution environment: gen2 or unspecified

- gen2: full Linux compatibility, the closest match to the Docker runtime M7 verified;
  same price; possibly slower cold starts. Unspecified lets Cloud Run choose, which
  may be gen1 (gVisor, emulated system calls) for this service.
- **Recommendation: gen2**, measured by T-LIVE-06. Risk if the cold start is slow:
  the page's wake-up notice covers it; the decision can be revisited with the numbers.

## 5. Usage limits of the public endpoint (audit G84; implemented by M6)

- M6 defaults: 60 turns per hour per client address, and USD 5.00 of model spend per
  UTC day per instance (so at most about USD 15 per day with three instances).
- Risk of a low turn limit: graders behind one campus network address share it; several
  TAs testing in the same hour could hit 60 and see "rate limited" (deployment "URL
  returns errors" no-credit trap). Risk of a high one: more abuse spend before the daily
  ceiling stops it.
- Risk of the spend ceiling: once reached, every chat answer is refused until 00:00 UTC.
  USD 5 covers roughly 100 to 300 ordinary turns per instance per day.
- Our own verification spends from the same per-instance budget and turn limit: a full
  run is 22 turns and about USD 1.6, so no two full runs within one hour.
- **Recommendation: 120 turns per hour per client and USD 5.00 per day per instance**,
  with provider-side budget alerts, and the daily smoke run reading `usage_limits` so a
  near-limit state is seen early. The owner may prefer USD 10 for more headroom during
  grading.

## 6. Fresh-project proof (audit G28, G50, G57; about 1 to 3 of 15 points at risk)

- Option A, a throwaway project: run the README commands in a new project, record it as
  T-DEP-01 evidence, then delete the project. Cost: a few cents of Cloud Run and
  Artifact Registry storage, a smoke run (about USD 0.19), and about an hour. It needs a
  billing account link (the education credit may apply only to its billing account).
  Strongest evidence that the commands work on an empty project.
- Option B, the shared project: every Assignment 2 resource is new there (its own
  repository, bucket, accounts, secrets, service), and the deploy log records `exists`
  or `creating` for each step. The project-wide pieces (APIs, the Firestore database)
  already exist, so those steps are proven only as no-ops.
- **Recommendation: option A** if the billing link is simple; otherwise B, with the
  limitation written in the evidence.

## 7. Keeping the URL answering through grading (audit G34, G52, G56)

- A daily `verify_live.py --checks smoke` run (health, a corpus turn, a web turn, and an
  Anthropic call; about USD 0.19 and a few Tavily credits each) until grades and the
  regrade window close, each kept as evidence.
- A Cloud Monitoring uptime check on `/health` matching `"status":"ok"`, with an email
  alert (see item 3 for its cost interaction). Command, to run only with approval:
  `gcloud monitoring uptime create csci599-a2-health --project <project>
  --resource-type=uptime-url --resource-labels=host=<service host>,project_id=<project>
  --protocol=https --path=/health --matcher-type=contains-string
  --matcher-content='"status":"ok"' --period=60 --timeout=10
  --user-labels=app=csci599-a2`. The alert policy and notification channel are set in
  the console.
- A billing budget alert on the billing account (owner only; `gcloud billing budgets
  create` needs the billing account ID).
- Before submission: record the remaining Tavily credits, the provider spend limits, and
  the credit expiry date; do not rotate keys or disable secret versions during the
  window.

## 8. Budget for the M8 live runs (to approve before they start)

| Run | Turns | Estimate (USD) | Proposed cap (USD) |
| --- | ---: | ---: | ---: |
| `smoke` | 3 | 0.19 | 0.30 |
| `full` (includes ten concurrent streams) | 22 | 1.58 | 2.50 |
| `durable` (one idle wait of 16 minutes, or a redeploy between phases) | 3 | 0.06 | 0.15 |
| `cold`, 3 samples per entry path (six idle waits of 16 minutes) | 6 | 0.48 | 0.75 |
| `settings` (read-only `gcloud`) | 0 | 0 | 0 |
| Held-out suite (T-LIVE-03) | suite-defined | to be estimated from the sealed suite | separate |

- Tavily: roughly 25 to 40 credits for `full` plus `cold` (one page example used 7 calls
  in a single turn in M5).
- The estimates are measured M4 and M5 costs times about 1.5; the mid-turn stop is the
  real bound. Each run's report records the actual spend.

## Also optional: request timeout 360 s

300 s (the handout's value) leaves 5 s beyond the computed 295 s need, which includes
a 30 s cold-start allowance. 360 s costs nothing extra (billing follows use) and lowers
the risk that a slow cold start plus a long turn ends without a `done` frame. The
recommendation is to keep 300 s unless the cold-start measurements show starts above
about 25 s.
