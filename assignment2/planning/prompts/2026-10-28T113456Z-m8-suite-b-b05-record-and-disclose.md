# Owner Decision: Record and Disclose Suite B's Single Failure (B05); No Fix, No Re-Acceptance

- Captured at (UTC): asked 2026-10-28T11:24:42.320Z and answered 2026-10-28T11:34:56.532Z,
  in the coordinating session.
- Source: the project owner, answering directly in the coordinating session.
- Capture mode: the owner selected an option written in English. This record repeats
  the question and the selected option.
- Relevant milestones: M8 (T-LIVE-03 live), M9 (`docs/evaluation.md`), M10.
- Basis:
  - M8's report `planning/evidence/m8-heldout-suite-b-live-20261028T111329Z.json`
    (commit 6acb13e on `a2/m8-cloud-run`): 12 cases ran, 11 passed and 1 failed, with
    0 inconclusive and 0 system errors; 42 of 43 criteria passed. The suite passes
    only when every case passes, so its `passed` field is false. It ran on revision
    `csci599-a2-00002-ngw` and cost USD 0.959.
  - The failure was B05 (compound), criterion B05-c1, "two or more distinct
    specialized agents" in turn 1. The judge found that the supervisor routed to the
    Research Agent and then finished.
  - Two other records show compound routing working:
    - M8's full run `m8-live-full-20261028.json` has two live multi-agent turns:
      `web-compound-two-agents` (research, then summary) and
      `compound-data-research` (data, then research);
    - the page's compound example ("How many Standards Track PEPs are currently
      Accepted, and what problem does PEP 701 solve?") fans out to two agents.

## Question

"Sealed suite B, run once live: 11 of 12 cases passed, 42 of 43 criteria. B05 failed
because the supervisor sent a compound question to the Research Agent only.
Multi-agent turns did work live elsewhere (2 turns in M8's full run), and the page's
compound example fans out. Under the held-out protocol, fixing B05 turns suite B into
regression evidence and needs a fresh suite. What now?"

## Selected option

"Record and disclose (Recommended)". The option said:
- no code change; the deployed build stays accepted;
- `docs/evaluation.md` and the M8 records state the result (11/12, 42/43), B05's
  cause, and the live multi-agent evidence;
- M9 and M10 continue now;
- stated risk: a grader testing other compound questions may see single-agent
  routing, about 1-3 orchestration points. The page example and the honest disclosure
  partly offset this.

Not selected: "Fix routing, re-accept". That option meant:
- change the supervisor's compound-routing rules;
- redeploy, and rerun the live checks and grader tasks;
- have a fresh suite C written independently and run once: about USD 3-5 of Claude
  Code, plus about USD 1-2 live;
- redo the M9b latency run then starting;
- about 2-3 more hours, with a regression risk in routing that passed 11 of 12.

## Effect

- T-LIVE-03 (live) is recorded as failed by the suite's rule. The record gives the
  exact counts, the failing criterion, the judge's reason, and the live multi-agent
  evidence. Nothing is rerun or rejudged.
- The production code and the deployed image stay as accepted. Revision
  `csci599-a2-00004-czm` serves the same digest `sha256:4bed118e...`.
- `docs/evaluation.md` (M9) and the M10 README or known-limitations section disclose
  the compound-routing weakness (audit G2/G24) and this result.

## Why this record is outside the repository

The coordinator does not commit. M8 commits this record unchanged in its completion
work. M9 commits an identical copy at the same path before it writes the disclosure.
