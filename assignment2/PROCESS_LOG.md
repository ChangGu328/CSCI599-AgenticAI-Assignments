# Process Log

## AI tools used

Claude Code (Claude Opus 5.5) wrote most of the code, tests and documents. I ran one
coordinating session plus one per milestone; separate review agents checked most
branches. The application calls Gemini 3.8 Flash,
GPT-6 Sol and Claude Sonnet 5.5; Sonnet also judged the live held-out suite.
`src/state/firestore_saver.py` adapts LangGraph's in-memory saver.

## Development narrative

The PEP retrieval pipeline and the three-provider router passed acceptance first.
Live runs exposed the hard problems:
- Gemini spent most of its output on thinking;
- Tavily errors hid inside successful tool results;
- agents sometimes hit the tool-round limit before answering.

The local held-out suite passed 9 of 12 cases. Two answers omitted PEP Python
versions, and the evaluator missed one reading. A follow-up PR fixed both, after
review caught a spend-meter regression. Some compound questions still reach only one
agent.

## Verification narrative

Beyond unit tests:
- question sets written by isolated agents and frozen before one run (retrieval,
  RAGAS, two sealed held-out suites);
- Firestore saver conformance on the emulator;
- fault injection for provider, Tavily and storage outages;
- container checks on two platforms, with every image layer scanned for secrets;
- live Cloud Run checks: ten concurrent streams, memory across a redeploy, cold
  starts, and a rate-limit spoofing probe.

Sealed suite B passed 11 of 12 cases live; I disclosed the failure. Gitleaks scanned
every commit.

## What I learned

The agents could not hold credentials or approve cloud and IAM changes, so I created
the secrets and approved each action. Trade-offs between grading risk, cost and time
were mine to decide, from the measurements:
- one warm instance, after 27 to 46 second cold starts;
- disclosing the held-out failure instead of tuning against it;
- reading the memory peak myself.

Fixes can break other things, so independent review mattered.
