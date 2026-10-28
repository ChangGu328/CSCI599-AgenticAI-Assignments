# Owner Decisions: R24 Option B, the M6 Paid-Run Budget with the LLM Judge, a Live Firestore Check in M6, and the M7 Keyed Runs

- Captured at (UTC): 2026-10-27T23:33:27.437Z, when the owner answered in the
  coordinating session.
- Source: the project owner, answering four questions directly in the coordinating
  session. The questions were based on the M6 session's notes
  `m6-r24-options-and-budget-20261027.md` and
  `m6-proposals-firestore-live-and-judge-20261027.md`, and on the M7 session's status
  note.
- Capture mode: the owner chose options written in Chinese. This record is a reviewed
  English rendering of the questions and of the chosen options.
- Relevant milestones: M6 (questions 1 to 3) and M7 (question 4). The same file is
  committed unchanged in both branches.

## Question 1: R24 (the answer streams only at the end of the turn)

The question said:
- In live runs, the answer starts streaming only after the agents finish. For the
  first 4.7 to 43 s only trace rows move, and the answer appears in the last 0.2 to
  3.9 s; the greeting had 2 token frames.
- The stream is real, but a grader may read it as "delivered only after generation
  completes" (the UI-05 trap).

Selected: "B: the definition plus page progress lines". The option said:
- T-UI-06's "several token frames" and "well before done" are defined in terms of
  generation; live run 3 meets this definition on every turn.
- While agents work, the answer area shows live progress lines built from the trace
  frames the page already receives (for example "Searching the PEP corpus...",
  "Searching the web...", "Writing the final answer..."). The first answer token
  replaces them.
- It is a page-only change, done by the page-fix session, at no cost and low risk.
- It does not move the first answer token earlier.

Not selected:
- A: the definition only.
- C: B plus streaming an agent draft (a backend change, medium risk).
- D: a shorter path to the first token (changes verified orchestration and routing
  evidence; not recommended).

## Question 2: the M6 paid-run budget

The question gave three runs, all after the freeze, with per-turn spend and sleep
checks before each turn:

| Run | Turns | Estimate (USD) | Cap (USD) |
| --- | --- | --- | --- |
| 1. Held-out suite run locally, including the LLM judge | about 12 | 0.75-0.95 | 1.60 |
| 2. GT-01 to GT-15 in the built-in browser (the page part of the live run) | about 13 | 0.50-0.65 | 1.00 |
| 3. Live T-MCP-04 fault cases | 3-4 | 0.15-0.30 | 0.40 |
| Total | | about 1.40-1.90 | 3.00 |

Tavily: about 25 to 53 calls.

Selected: "Approve, including the LLM judge". The option said:
- Each held-out criterion is judged by one fixed Anthropic `claude-sonnet-5-5` call.
- The prompt is frozen with its hash, and the raw records are kept for audit.
- Stop before any turn that could cross a cap, and stop and report on any failure.

Not selected:
- approve, but judged manually by the coordinator;
- ask before each run.

## Question 3: a bounded live T-STATE-01 check in M6

The question described the check:
- its own root collection, under 150 writes, inside the free quota (about USD 0),
  with full cleanup;
- what it tests: process A writes and process B continues the conversation, sessions
  stay isolated, pruning works, and the TTL field is present.

It also stated the precondition. This machine has no Application Default Credentials
yet, so the owner must run `gcloud auth application-default login` and authorize in
the browser; the coordinator cannot sign in on the owner's behalf.

Selected: "Run it in M6". The option said:
- it retires M8's persistence risk early, and M8 still runs T-LIVE-07 (memory kept
  after instance replacement);
- the owner first runs the ADC login;
- risk: a failed cleanup leaves test documents, and the report lists their paths.

Not selected: "Leave it to M8".

## Question 4: the M7 keyed runs (T-CON-02 with real keys)

The question said all offline M7 container checks had passed. The keyed runs are:
- A: start the container and read /health, about USD 0;
- B: the M5 8-turn live set against the container, estimate USD 0.33, cap USD 0.60.

Selected: "A now, B after the M6 merge". The option said:
- A is free and finds credential issues inside the container early (TLS, SDKs);
- B runs once, on the final code after the M6 merge. It is pre-approved here, cap USD
  0.60, to avoid paying twice.

Not selected:
- both A and B after the M6 merge;
- ask again later.

## Why this record is outside the repository

The coordinator does not commit. The M6 and M7 work units each commit this file
unchanged before acting on it. The page-fix session cites question 1.
