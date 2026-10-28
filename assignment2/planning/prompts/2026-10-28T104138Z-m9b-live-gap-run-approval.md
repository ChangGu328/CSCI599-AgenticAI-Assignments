# Owner Approval: The M9b Live Latency Gap Run (25 Frozen RAGAS Questions, Cap USD 1.50)

- Captured at (UTC): the question was asked at 2026-10-28T10:40:27.806Z and answered at
  2026-10-28T10:41:38.207Z, in the coordinating session.
- Source: the project owner, answering directly in the coordinating session.
- Capture mode: the owner selected an option written in English. This record repeats
  the question and the selected option.
- Relevant milestone: M9 (M9b; T-EVAL-02, and the handout's Section 5 item 4,
  latency measurements).
- Basis: the M9a session's proposal to the coordinator (about 10:38Z). The proposal
  set out:
  - the runner `src/eval/live_latency.py` at `00d9406`, offline-tested with 16 tests;
  - the turn list: the 25 questions of `evaluation/m9/ragas_questions_v2.json`
    (sha256 prefix 20995cfb), one turn each, in order;
  - a new session per turn, one turn at a time, with no concurrency;
  - one GET /health before the run and one after it;
  - an estimate of USD 0.53;
  - a cap of USD 1.50: a turn is refused when spend plus the turn estimate passes the
    cap minus USD 0.25. The tool's hard ceiling is USD 2.00.

## Question

"M9a asks to run one paid live pass for the M9 latency report, after M8 finishes: the
25 frozen RAGAS questions, one at a time, against the deployed URL. The handout
requires per-query latency broken down by retrieval, LLM call and total. M8's records
lack the retrieval timings and the server total, which this pass captures. Approve
it?"

## Selected option

"Approve, cap $1.50 (Recommended)". The option said:
- the estimate is USD 0.53, for about 7 minutes, with no concurrency;
- it runs only after M8 is done, meaning the cold samples, suite B, the spoof probe
  and its restore;
- it fills the handout's required breakdown, and the rest reuses M8's records;
- the stated risk is small spend on the shared per-instance meter, well under USD 5
  per day. Grading has not started.

Not selected: "Skip it". That option said there would be no spend.
`docs/evaluation.md` would then report LLM and total times from M8's records, and
state that retrieval timings were not measured live. The latency bullet would be only
partly covered, a likely point risk on the evaluation report.

## Conditions

- The run starts only when the coordinator says M8 is done and the URL is free.
- It runs once. It stops at the cap, or on any failure, and reports.
- Its report is recorded unchanged, and it is value-free: no key values.
- The run's spend is added to M9's spend record. M9a's earlier RAGAS budget is
  separate.

## Why this record is outside the repository

The coordinator does not commit. The M9 work unit commits this record unchanged before
it runs the pass.
