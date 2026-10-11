# Cost Ledger

This ledger keeps the per-run usage details and report links. The README's
[cost disclosure](../README.md#cost-disclosure) summarizes them by phase. The text
below was moved from the README when it was condensed in M7; the figures are
unchanged, and every figure comes from the linked run reports.

Billed amount: the owner read an OpenAI API charge of USD 3.03 from the OpenAI billing
page on 2026-10-11
([record](prompts/2026-10-11T100044Z-openai-charge-and-m7-records.md)). It covers the
gpt-5.6-sol usage below and excludes Tavily and Google Cloud, whose billed amounts were
not confirmed.

M1 probes keep online usage bounded and record executed modes and model token
counts when available. The configured follow-up used five model calls across one
failed attempt and one successful integration run, totaling 1,126 reported input
and 192 output tokens, plus one credential-backed Tavily search. See the
[configured-provider evidence](evidence/m1-configured-provider-verification-20260925.json). Consult the latest preflight evidence to distinguish calls
actually made from unverified gates. No application build or deployment is claimed.
M2's [local HTTP run](evidence/m2-http-local-20260925.json) used six
successful GPT-5.6 Sol requests, with 744 reported input tokens and 126 output tokens;
no MCP calls occurred. These are observed usage counts, not an account-wide billing
statement. No deployment charges were incurred by these local checks. The keyless
Tavily exploration endpoint is free and rate limited.

The superseded M3 run used six successful model calls with 4,566 input and 172
output tokens plus two Tavily searches. Those immutable reports describe the former
third-server integration and are not replacement acceptance evidence. The replacement
online protocol run made one geocoding call, one forecast call, and one Tavily search
without a model. Its production HTTP run used seven successful model calls with
6,811 input and 264 output tokens across Filesystem, dependent weather, and Tavily
tasks. The weather API is keyless for non-commercial use, but its current terms and
rate limits must be rechecked. See the
[M3 evidence boundary](M3_MCP_INTEGRATIONS.md#repeatable-acceptance).

M4 development used three separately recorded runs. The
[first failed attempt](evidence/m4-behavior-development-20260930.json)
used five model calls, 4,006 input tokens, and 136 output tokens. The
[failed follow-up](evidence/m4-behavior-development-followup-20260930.json)
used five calls, 4,730 input tokens, and 136 output tokens. Both stopped after the
search case failed. The
[accepted run](evidence/m4-behavior-development-accepted-20260930.json)
used eight calls, 7,068 input tokens, and 271 output tokens. Development therefore
totals 18 model calls, 15,804 input tokens, 543 output tokens, three Tavily searches,
one geocoding request, and one forecast request. The verifier performs no automatic
paid-call retries; each follow-up has its own preserved evidence and rationale.
The [held-out run](evidence/m4-behavior-heldout-20260930.json) added eight
model calls, 7,248 input tokens, 266 output tokens, and one call each to Filesystem,
Tavily, geocoding, and forecast. Across all four M4 runs, including both failures,
the total is 26 model calls, 23,052 input tokens, 809 output tokens, four Filesystem
reads, four Tavily searches, two geocoding requests, and two forecast requests.

M5 offline fault and safety tests make no provider or external API calls. Actual
M5 live usage, including the failed native attempt, is:

| M5 run | Model calls | Input tokens | Output tokens | Tool calls |
| --- | --- | --- | --- | --- |
| [Native initial, failed](evidence/m5-native-online-local-20260930.json) | 8 | 7,519 | 313 | 4 |
| [Native corrected, passed](evidence/m5-native-online-followup-20260930.json) | 14 | 12,267 | 433 | 4 |
| [Renewed development, passed](evidence/m4-behavior-m5-development-20260930.json) | 8 | 7,774 | 266 | 4 |
| [Fresh held-out, first execution passed](evidence/m4-behavior-m5-heldout-20260930.json) | 8 | 7,607 | 267 | 4 |
| Total | 38 | 35,167 | 1,279 | 16 |

Each run made one call each to Filesystem, Tavily, geocoding, and forecast: four
calls per capability across these runs. The corrective native attempt had a separate
recorded rationale and fresh report; no verifier automatically retries paid calls.
These are observed counts, not a currency invoice. No Docker or GCP work occurred.

The ADR 0015 Tavily search policy correction made two live runs: development passed
and its held-out run failed one case. Together they used 16 model calls, 15,307 input
and 534 output tokens, two Tavily searches, four weather API calls, and two Filesystem
calls ([verification](evidence/tavily-policy-verification-20260930.json)). This paragraph
was added in M7, because the earlier README omitted these runs; the README total
includes them.

The post-PR-10 acceptance repair retained nine additional bounded runs, including
three failed development attempts and two diagnostic-only search executions.
Together they used 51 model calls, 53,808 input tokens, and
1,687 output tokens; tool counts and every run are recorded in the
[repair report](evidence/answer-repair-verification-20260930.json).
These are additional observed counts, not a currency invoice. Application-level
quotation correction may consume one extra call inside the existing budget; SDK
transport retries and verifier automatic retries remain zero.

The Claude Code cross-audit smoke test made 11 chats with 20 model calls, 27,067
known input and 805 known output tokens (one failed call has unknown usage), and nine
tool calls. The ADR 0018 repair then made three live runs with 21 model calls,
28,688 input and 2,817 output tokens, six Tavily searches, two Filesystem reads, and
one geocode and forecast. It includes the failed held-out attempt; see the
[audit](evidence/cross-audit-20260930.json) and
[repair](evidence/output-budget-verification-20260930.json) reports. Under
ADR 0020, production has no configured output or call ceiling, so per-request usage
is bounded only by the 180-second turn deadline, concurrency, and upstream quotas.
The ADR 0019/0020 work made six live runs, including one diagnostic replay: 53 model
calls, 80,726 input and 4,834 output tokens, eight Tavily searches, four Filesystem
reads, and six geocodes and six forecasts. See the
[verification report](evidence/unbounded-verification-20261001.json).
The medium/low audit repairs made six live runs, including one failed verifier run:
72 model calls, 173,531 known input and 10,055 known output tokens (one deadline-cut
stream has unknown usage), 16 Tavily searches, six Filesystem reads, and eight
geocodes and eight forecasts. See the
[repair report](evidence/audit-ml-verification-20261001.json).
The ADR 0023 repairs made eight live runs, including the failed held-out run and one
diagnostic replay: 72 model calls, 124,203 known input and 5,986 known output tokens
(one deadline-cut stream has unknown usage), 16 Tavily searches, six Filesystem reads,
and six geocodes and six forecasts. See the
[verification report](evidence/pre-m5c-verification-20261002.json).
The [final pre-M5C audit](evidence/final-pre-m5c-audit-20261002.json) smoke test
made 12 model calls (11,543 input and 360 output tokens) across seven chats. The
docstring-only F1 correction then needed a new freeze: a development run and a fresh
held-out run, 16 model calls with 16,297 input and 539 output tokens, both 4/4. See
the [F1/F2 report](evidence/final-audit-docs-verification-20261002.json).
M6 used Google Cloud resources billed to the owner's education billing account.

In the first project, `csci599-assignment1-510707` (deleted by the owner):
- one Cloud Build build of about 101 seconds;
- a 143.5 MB image and a 253 KB source archive;
- Cloud Run requests and logs.

Its live acceptance made 22 model calls, with 21,493 input and 721 output tokens.

In the current project, `csci599-agenticai-510708`:
- two Cloud Build builds of about 102 and 108 seconds, the first for the stopped
  `us-west1` redeployment;
- two 143.5 MB images, in `us-west1` and `us-west2`, and a 772 KB source archive;
- two Cloud Run services, with request-based CPU and scale-to-zero;
- Cloud Logging metadata.

Its two Los Angeles live runs made 45 model calls, with 44,162 input and 1,495 output
tokens, plus four Filesystem reads, five Tavily searches, four geocodes, and four
forecasts.

Cloud billing data is not available through the CLI, and the charge for this usage has
not been confirmed. The owner should check the Billing reports page. This disclosure
makes no claim that the usage fell within free tiers.

M5C container acceptance ran four full container runs. The first two failed before any
paid request. The last two each made 14 model calls: 28 calls in total, with 25,894
input and 878 output tokens, and two Filesystem reads, two Tavily searches, two geocodes,
and two forecasts. The smoke runs used only synthetic credentials and made no paid call;
their outage check sends a deliberately invalid key to Tavily. Image builds used local
Docker only; no Cloud Build or registry was used.

The ADR 0026 trip-notes renewal on 2026-10-07 made seven live runs, all passing on
their first attempt: 90 model calls with at least 150,315 input and 6,537 output tokens
(one deadline-cut stream in the output-budget run has unknown usage), eight Filesystem
reads, ten Tavily searches, ten geocodes, and ten forecasts. Per run:

| Run | Model calls | Input tokens | Output tokens |
| --- | --- | --- | --- |
| Development, regression, held-out suites | 24 | 28,518 | 830 |
| Native M5 | 14 | 15,258 | 447 |
| Output-budget verifier | 14 | 63,442 known | 3,985 known |
| Local container (Docker only) | 14 | 15,243 | 432 |
| Live acceptance on Cloud Run | 24 | 27,854 | 843 |

In GCP it added one Cloud Build build of about 103 seconds, one more image in the
`us-west2` repository, and revision `csci599-a1-00002-g5r`. The earlier revision and
its image were then deleted. See the
[completion record](evidence/la-travel-notes-completion-20261007.json).

The ADR 0027 SDK patch made eight more live runs, including the failed held-out run and one
diagnostic: at least 82 model calls with 93,520 input and 2,695 output tokens. The
diagnostic chat's usage was not captured; it was bounded at four model calls. Tool use was
eight Filesystem reads, nine Tavily searches, eight geocodes, and eight forecasts. GCP
added one Cloud Build build of about 90 seconds, one image, and revision
`csci599-a1-00003-zrg`; the superseded revision and its image were then deleted. See the
[ADR 0027 completion record](evidence/sdk-advisory-completion-20261007.json).
