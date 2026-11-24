# ADR 0039: Spike A-3 Pins claude-haiku-5-5 as Primary and gemini-3.5-flash-lite as Fallback

- Captured at (UTC): 2026-11-24T05:05:51Z
- Status: accepted. The primary is the owner's decision; the fallback and the
  way the results are reported are the agent's decision under ADR 0036, item
  4. The owner may change either.
- Milestone: M1 (check T-LLM-01; spike A-3); M3 (the model factory, spike
  A-7); M12 (check T-LLM-02, the README's model-access section).
- Source: plan Section 13, rows A-3 and A-7; check T-LLM-01 and rule 2 of
  `planning/TEST_PLAN.md`; ADR 0036 (routes and the choice of primary and
  fallback); ADR 0034 (the spike code stays out of the archive); the two
  preregistrations `planning/evidence/m1-a3-preregistration-20261121.json` and
  `planning/evidence/m1-a3-preregistration-gemini-rerun-20261124.json`; the
  result files, run logs, checks and summary named under Evidence;
  [owner's pick](../prompts/2026-11-23T214642Z-owner-picks-claude-haiku-5-5-as-the-primary-model.md).

## Context

Row A-3 of plan Section 13 asks whether a Claude API model (route 4,
preferred by the owner) and a Gemini API model (route 3, the fallback) end
cases with schema-valid tool calls and structured output on the project's
draft schemas. Its gate: at least 95 percent of about 50 cases within 2
attempts, the 95th-percentile latency recorded, and a sustained rate at or
above a threshold logged before the bake-off. Check T-LLM-01 asks for a
record that gives the five routes an outcome in order and pins, by model id
with the date it was read, a passing Claude candidate as primary, chosen by
the owner, and a passing Gemini candidate or none as fallback.

The harness (`spikes/a3_bakeoff`, kept out of the archive by ADR 0034) runs
50 cases per candidate on the draft schemas: 26 tool cases that name the tool
to call and 24 structured-output cases. A case passes when a schema-valid
tool call of the named tool, or a schema-valid structured output, arrives
within 2 attempts; 48 passes are needed. One tool rule holds on both routes.
A probe then sends one case from 10 workers, at most 40 requests in a
120-second window. The threshold is 10 requests per minute: proposed by the
implementing agent and confirmed by the M1 coordinator on 2026-11-20, not an
owner decision, and logged in the first preregistration, written at
2026-11-21T17:02:08Z.

The bake-off ran in three steps:

1. 2026-11-21, harness d318b11, preregistration a8640778 (written by the
   ledger run m1-a3-preregister and pinned by note
   `20261121T170237375807Z-note-5ef3b20312` and commit 7f9f8da, before the
   first paid request at 17:03:15Z). The three Claude candidates were
   measured. The two Gemini candidates were not: the harness kept only a
   bound method of the google-genai client, the SDK closed its HTTP client
   when the client object was collected, and every Gemini attempt failed
   before a request was sent (note `20261121T172659168417Z-note-852ad5a4d4`).
2. 2026-11-24, harness b60a0eb (the fix) and a second preregistration,
   c4091c9e, written for the Gemini rerun (ledger run
   m1-a3-gemini-rerun-preregister at 03:59:10Z; note
   `20261124T035931802030Z-note-f59f09fbef`; commit 51fafca), with the spend
   recorded so far as prior spend. Both Gemini candidates were measured.
3. 2026-11-24, after the Gemini reruns, the same preregistration:
   claude-haiku-5-5 again, decided and recorded before the run (note
   `20261124T041705522158Z-note-6004695cf9`; commit 92b4b42), for the reason
   in Decision, item 5. It ran last, after both Gemini candidates, not first
   as step 3 of the harness README's live procedure orders; the figures are
   not affected.

## Results

Every case of every measured run passed on its first attempt; no reply was
refused, cut at its bound or rate-limited, and every probe used its 40
requests with no failure.

| Candidate (route), run | Model as the provider reported it | Passes | Median / p95 | Probe | Case phase, per case (USD) |
| --- | --- | --- | --- | --- | --- |
| claude-haiku-5-5 (4), 11-21 | claude-haiku-5-5, created 2026-10-07T18:00:00Z, read 2026-11-21T17:03:15Z | 50 of 50 | 1.85 / 4.87 s | 6 s | 0.018041, 0.00036 |
| claude-haiku-5-5 (4), 11-24 | claude-haiku-5-5, created 2026-10-07T18:00:00Z, read 2026-11-24T04:17:27Z | 50 of 50 | 1.89 / 4.67 s | 7.4 s | 0.017703, 0.00035 |
| claude-sonnet-5-5 (4), 11-21 | claude-sonnet-5-5, created 2026-09-28T00:00:00Z, read 2026-11-21T17:16:43Z | 50 of 50 | 2.03 / 2.76 s | 8 s | 0.302308, 0.0060 |
| claude-opus-5-5 (4), 11-21 | claude-opus-5-5, created 2026-09-21T16:24:00Z, read 2026-11-21T17:19:25Z | 50 of 50 | 2.26 / 3.02 s | 22 s | 0.616016, 0.0123 |
| gemini-3-1-flash-lite (3), 11-24 | models/gemini-3.1-flash-lite, version 3.1-flash-lite-05-2026, read 2026-11-24T04:00:00Z | 50 of 50 | 0.97 / 1.70 s | 3.8 s | 0.019943, 0.00040 |
| gemini-3-5-flash-lite (3), 11-24 | models/gemini-3.5-flash-lite, version 3.5-flash-lite-07-2026, read 2026-11-24T04:02:28Z | 50 of 50 | 0.84 / 1.51 s | 3.3 s | 0.027212, 0.00054 |

The first column names the harness candidate; the second gives the model as
the provider's Models API reported it. The model id sent is the Claude id
itself and, for Gemini, the name without its `models/` prefix. The median and the p95 latency are nearest rank
over every attempt. The probe column is the time the probe took for its 40
requests: the phase times for the first run, whose result schema has no
elapsed-time field, and the recorded elapsed time for the 2026-11-24 runs.
Costs are list prices from the preregistered price table, thinking tokens
billed as output, and exclude the probe; the result files hold the totals
with the probe. The Gemini API reported no thinking-token count on any
attempt, so those counts mean "none reported".

## Decision

1. Route outcomes, in the handout's order:
   1. ChatGPT Edu sign-in: not used (ADR 0036, item 1).
   2. NVIDIA NIM: not used, by the owner's decision (ADR 0036, item 1).
   3. Gemini API: measured; both candidates pass. The fallback is
      gemini-3.5-flash-lite (item 3).
   4. Claude API: measured. claude-haiku-5-5 passes under the second
      preregistration (2026-11-24); its 2026-11-21 result, like those of
      claude-sonnet-5-5 and claude-opus-5-5, is pass as the pinned code
      judged it and incomplete under the literal first text (item 5). The
      primary is claude-haiku-5-5 (item 2).
   5. Local models: not used for the agent (ADR 0036, item 1).
2. Primary: model id `claude-haiku-5-5` on the Claude API, the owner's pick
   on 2026-11-23 among the three Claude candidates, which had passed as the
   code judged them; judged under the second preregistration, whose text the
   code matches, its later run passes. The Models API resolved the id to
   `claude-haiku-5-5`, created 2026-10-07T18:00:00Z, on 2026-11-21 and again
   on 2026-11-24. The settings it was measured with are the starting point of
   the M3 model factory: adaptive thinking at effort medium, `max_tokens`
   6144, strict tools with `tool_choice` auto and the tool named in the
   request, structured output through `output_config`. Its cost per case is
   about a seventeenth of Sonnet's and a thirty-fourth of Opus's, and below
   either Gemini candidate's; its p95 latency, 4.87 s and 4.67 s, is the
   highest of the five.
3. Fallback: model id `gemini-3.5-flash-lite` on the Gemini API (harness
   candidate gemini-3-5-flash-lite), which the Models API reported on
   2026-11-24 as `models/gemini-3.5-flash-lite`, version
   `3.5-flash-lite-07-2026`. Both Gemini candidates pass with the same
   result; this one has the lower latency (median 0.84 s, p95 1.51 s, against
   0.97 s and 1.70 s) at a higher price (USD 0.00054 per case against
   0.00040). The fallback serves only while the primary's provider is
   unavailable, so latency weighs more than a fraction of a cent per case.
4. The rate. Every probe used its request budget within seconds, so each
   rate reads 20 requests per minute: 40 usable replies inside the
   120-second window, the most this probe can show. The rate is counted over
   the whole window, so ending early cannot raise it: every route answered at
   least twice the threshold's 20 requests within the window. It says nothing
   about a longer load, per-day quotas or credits. Spike A-7 (M3) projects
   the campaign at a measured rate and has only this lower bound until it
   measures its own; no record calls 20 requests per minute a sustained
   capacity.
5. The two preregistrations, under rule 2 of the test plan. Rule 2 forbids
   weakening a pass condition after its check has run. The T-LLM-01 row and
   the A-3 gate of plan Section 13 did not change, and the two
   preregistrations have the same gate numbers (50 cases, 2 attempts, 48
   passes), threshold, probe settings, cases, tool and response schemas,
   prices and worst cases, with identical digests of the configuration, the
   case file and the schemas. Their rule texts differ (listed below). Two
   differences bear on verdicts:
   - The first difference: the first preregistration's `gate.verdict_rule`
     says that the rate verdict is pass or fail "only when the measurement ran
     its whole window", and its scope text says that the probe case is "sent by
     concurrency workers for window_seconds, at most max_requests requests",
     "so the rate it can show is at most max_requests per window". The code
     it pins by digest (d318b11) ends the probe when the 40 requests are used
     and judges the rate then, as every probe did.
   - Read literally, that text makes the 2026-11-21 Claude rate verdicts, and
     with them their A-3 verdicts, incomplete; the code made them pass. This
     record adopts neither reading for those three results: it reports each
     as "pass as the pinned code judged it, incomplete under the literal
     text", and no pin rests on them.
   - Read literally, the first text would make every run incomplete, the
     2026-11-24 runs included, since each of their probes also ended at its
     budget. The pins therefore rest on the second preregistration, which
     states the rule as the code applied it from d318b11 on ("at the end of
     its window or when its request budget was used up"). That text was
     written after the first results were seen, and pinned before every run
     judged under it, so no verdict under it rests on a change made after its
     run. The pins rest only on those runs: claude-haiku-5-5 (2026-11-24) and
     both Gemini candidates.
   - The second difference: under the second preregistration's
     `local_error_rule` and verdict rule, the first Gemini run's closed-client
     failures would be local errors and its verdicts incomplete, not the
     measured failures and fail verdicts that its files record. No pin rests
     on them, and route 3's outcome comes from the rerun only (item 6).

   The order of events: the independent checks of the first run (2026-11-23,
   21:32Z to 21:43Z, before the owner's pick) noted the wording; commit
   b60a0eb corrected the text in the harness without a rerun; the checks of
   the Gemini rerun (04:05Z to 04:15Z) raised it again; the second Haiku run
   was decided at 04:17:05Z and recorded before it ran; both Haiku results
   are kept. The owner's pick stands: claude-haiku-5-5 passes under the
   second preregistration, and under the literal first text the alternatives
   the owner was shown would be incomplete, not failed.
6. The first Gemini run's two result files are kept as labelled defect
   evidence, not as measurements: they read fail with 0 passes because no
   request was sent, and their recorded cost (USD 1.351242) is the cost rule's
   bound for attempts that may have been billed, not a charge. Route 3's
   outcome comes only from the rerun.
7. The 2026-11-21 Claude results were graded by the grader of d318b11, whose
   patterns accepted a trailing newline. Regraded offline with the grader of
   b60a0eb, from a git archive of that commit, every regraded attempt of the
   six measured results kept its verdict: 149 of the 150 Claude attempts of
   the first run, 45 of 50 for each Gemini candidate and 50 of 50 for the
   second Haiku run. The 11 others have an excerpt cut at the 500-character
   limit and were not regraded. The script and its counts are in the
   evidence.

## Differences between the preregistrations

From the first (a8640778, schema version 4) to the second (c4091c9e,
version 5). Apart from the probe ending at its request budget, which the
rewritten verdict rule covers and which happened in every run, none of the
conditions that the new rules handle occurred in the runs judged under the
second preregistration:

- `gate.verdict_rule`: the rate-verdict wording of item 5; local and access
  errors added to the reasons that make a case verdict incomplete.
- Added: `gate.stop_rule` (a reply's content is read only when it finished
  its turn), `access_error_rule`, `local_error_rule` and
  `identity_lookup_rule`; a lookup that meets an access error, a transport
  error or a timeout refuses its candidate before its marker, with no result
  written and the printed line as its only record.
- `rate_limits.rule`: a Gemini 503 counts as a rate-limit answer.
- `sustained_rate.scope`: rewritten to state the probe's ceiling.
- `inputs.harness_sha256`: 76f677d4 to e799d306 (the fix of b60a0eb: the
  client lifetime, the Gemini identity lookup, the pinned endpoint, local
  errors, the ECMA-262 pattern semantics of the grader, probe records).
- The prior spend (Claude USD 1.524486 and Gemini USD 1.351242, the
  recorded figures), and with it `remaining_cap_usd` (45 to 42.124272) and
  the remaining approvals; claude-opus-5-5 is not admitted under the second
  preregistration. `created_at` differs.

## Spend

Preregistered worst cases: route 4 USD 23.673027 of the USD 25 approval
(the owner approved it after being shown about USD 22, before the
coordinator's probe settings raised it), route 3 USD 1.357924 of USD 3, all
paid candidates USD 25.030951 of the USD 45 cap that covers every paid model
call of the project; under the second preregistration route 3's worst case
was USD 1.357924 of the USD 1.648758 left.

Recorded by the result files, at list prices: Claude API USD 1.551364 (the
three candidates on 2026-11-21 and the second Haiku run); Gemini API USD
0.070588 (the rerun), plus the first run's recorded bound of USD 1.351242,
for which no request was sent. Against the approvals, as recorded: Claude
USD 1.551364 of 25, Gemini USD 1.421830 of 3, and USD 2.973194 of the cap.
At list prices, about USD 1.62 was charged for requests that reached the
APIs; this was not checked against the providers' billing.

## Checks of the results

Three rounds of independent read-only checks, each with lenses that
recompute, regrade, and test provenance and privacy: of the first run (the
Claude results hold), of the Gemini rerun (both hold) and of the second Haiku
run (it holds). The third round also had a critic who checked every claim of
an earlier draft of this record and its evidence against the raw files, and
a fourth round checked the revisions; the findings of the fourth round were
fixed without a further check. Their findings and how
each is handled are in `planning/evidence/m1-a3-skeptic-20261124.json`. Ten
structured-output replies of the Gemini rerun (five per candidate) and one
Claude reply of the first run are cut at the excerpt limit, so their pass
verdicts rest on the harness grader alone; were three of one Gemini
candidate's five wrong, it would fall to 47 passes. That each
preregistration was pinned before the first paid request judged under it is
attested by local ledger times and commits only, and each run event's dirty
flag shows the tree when the run ended; that the code that ran is the
preregistered code rests on the harness's refusal to run when its source
digest differs from the preregistration's.

## Alternatives

- claude-sonnet-5-5 or claude-opus-5-5 as primary: lower p95 latency and,
  likely, stronger reasoning over several steps, at 17 and 34 times Haiku's
  cost per case; the owner chose Haiku. By the agent's rough estimate, the
  planned evaluation would cost about USD 100 to 300 on Sonnet and more on
  Opus, beyond the cap.
- gemini-3.1-flash-lite as fallback: the same pass result at about three
  quarters of the price per case, with higher latency.
- No fallback: allowed by T-LLM-01, but ADR 0036 wants a measured fallback,
  and both Gemini candidates pass.
- Adopt the literal reading of the first text for the 2026-11-21 Claude
  results: with no passing Claude candidate from that run, the choice would
  wait for a rerun; the second Haiku run gives one. Adopt the code's reading:
  that would read a preregistered text in the way that passes, after the
  check ran, which rule 2 forbids. Item 5 reports both and adopts neither.

## Consequences

- Grading risk: low to medium for LLM-02, a should requirement. All five
  routes have an outcome and both measured routes have results, but both
  Gemini candidates pass with lower latency than Haiku, so the README must
  give the reason for route 4 over route 3 plainly: the owner's preference
  (ADR 0036) with the measured cost and latency, and say that the Gemini
  free tier was not measured. Medium for the rate wording if the README or
  the slides called 20 requests per minute a sustained rate; they must say
  "at least 20 requests answered in a 120-second window". Low for item 5,
  since no pin rests on either reading. LLM-05 applies because the Gemini
  API was used: the evaluation report's cost analysis lists the A-3 Gemini
  charges (USD 0.070588 at list price) as their own line, apart from check
  T-LLM-04, which sums only the M11 telemetry.
- Technical risk: medium. Haiku may reason less well over several steps
  than the larger models; the deterministic tools and the verification nodes
  of the plan carry the arithmetic and the checks, the M3 thin slice
  measures task success, and the model can change before the sealed test set
  (M9) only through a new decision record. Its p95 latency of about 5 s
  counts against the Cloud Run request timeout of spike A-9 (M3). Its price
  holds for prompts up to 100,000 tokens; longer prompts cost five times as
  much.
- Carried forward (the spike harness is not changed again): the M3 model
  factory checks and records the model of every reply; a structured-output
  reply that also holds a function call fails; full replies, or their
  digests, are kept so that every verdict can be checked again; spike A-7
  measures tokens per session and a request rate of its own before it
  projects the campaign; the M12 README states the route 3 reason above.

## Evidence

- `planning/evidence/m1-a3-result-claude-haiku-5-5-20261121.json`,
  `m1-a3-result-claude-sonnet-5-5-20261121.json` and
  `m1-a3-result-claude-opus-5-5-20261121.json` (first preregistration);
  `m1-a3-result-gemini-3-1-flash-lite-20261124.json`,
  `m1-a3-result-gemini-3-5-flash-lite-20261124.json` and
  `m1-a3-result-claude-haiku-5-5-20261124.json` (second preregistration).
- `planning/evidence/m1-a3-defect-gemini-3-5-flash-lite-first-run-20261121.json`
  and `m1-a3-defect-gemini-3-1-flash-lite-first-run-20261121.json`: not
  measurements (item 6).
- `planning/evidence/m1-a3-run-logs-20261124.txt` (the printed output of
  every A-3 ledger run except m1-a3-preregister, whose output was not kept,
  and the markers), `m1-a3-regrade-20261124.py.txt` (the regrade of item 7),
  `m1-a3-skeptic-20261124.json` (the checks and dispositions) and
  `m1-a3-summary-20261124.json` (the figures, the routes and pins, the
  preregistrations, the ledger events, the spend, the regrade and the
  digests).
- `planning/evidence/m1-record-corrections-20261124.md` (the wording of note
  f59f09fbef and of commits 51fafca, b60a0eb and d9156bc, the first
  preregistration's rule text, and "passing" in the record of the owner's
  pick).
