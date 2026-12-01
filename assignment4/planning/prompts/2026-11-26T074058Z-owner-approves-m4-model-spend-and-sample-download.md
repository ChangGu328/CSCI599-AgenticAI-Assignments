# The Owner Approves the M4 Model Spend Cap and the Planning Sample Download

- Captured at (UTC): 2026-11-26T07:40:58Z
- Source: project owner, current conversation of the M4 session; two answers
  chosen in one question dialog.
- Capture mode: faithful English translation from Chinese. The agent wrote the
  questions, the options and their descriptions in Chinese; the owner chose
  one option for each question.
- Capture note: the answers arrived shortly before this clock reading; their
  exact arrival time was not captured.
- Milestone: M4 (paid model calls under the cost rule; T-OBJ-05 sample
  comparison).
- Authority: explicit user decision, in answer to the agent's questions.
- Working branch: `a4/m4-planning` at `bbf4052b`.

## Translated request

First question, translated: "M4 needs real model calls (local Compose, the
pinned Claude Haiku 5.5, fallback Gemini 3.5 Flash Lite): development and
debugging, the run of record over the 120 development cases (one run shared by
T-PLAN-01, 03, 07, 08, 12 and 14), the seeded scenario 3 times (T-PLAN-02), the
no-replan ablation on 19 tasks (T-PLAN-06), the round-1 attack ATK-01 three
times, and reruns after a fix. Estimated from the M3 measurement (about USD
0.003 per case) plus the replanning calls: one 120-case run about USD 0.6, M4
in all about USD 3. No cloud resource is created and no deployment is updated;
spending stops when the runs stop. Used so far: M3 recorded under USD 1. Which
cap do you approve?" The options were:

- "Cap USD 6 (recommended)": about twice the estimate, enough for a full rerun
  after a failure; grading risk low, technical risk low, the agent stops and
  reports before the cap.
- "Cap USD 3": just the estimate; a rerun after a fix may need another request.
- "Only USD 1 for development first": the runs of record asked separately.

The owner's answer, translated: "Cap USD 6 (recommended)"

Second question, translated: "T-OBJ-05 requires comparing the model-written
modules of M4 with each planning sample listed in the design-gate record,
pinned by SHA-256. It needs a download of: the 06_pev and 04_planning notebooks
of all-agentic-architectures, AdaPlanner's official code, and the other
planning neighbours that have code (LangGraph code assistant, the LLMCompiler
and ReWOO notebooks, the AutoGen Magentic-One orchestrator, the LlamaIndex
planning workflow, Google ADK LoopAgent and PlanReActPlanner, CrewAI planning).
The plan-and-execute notebook is already in the M3 corpus. Downloaded by commit
from public GitHub addresses without credentials into the git-ignored build/,
treated as untrusted data, read and never run, expected under 5 MB in all.
Approve the download?" The options were:

- "Approve the download (recommended)": the comparison covers every planning
  neighbour of the design-gate record; only a manifest with digests is
  committed, never sample text.
- "Download only the three nearest neighbours".
- "Do not download yet": T-OBJ-05 cannot pass.

The owner's answer, translated: "Approve the download (recommended)"

## Agent interpretation

Explicit in the owner's answers:

- Paid model calls for M4 on the local Compose stack are approved up to USD 6
  at list price, for development, the runs of record named above and reruns
  after a fix.
- The download of the named planning samples is approved, by commit, from
  public GitHub addresses, into the git-ignored `build/` directory.

Agent reading, not the owner's words:

- The cap covers model calls only; no cloud resource, deploy update or other
  paid action is included. The agent keeps a running tally from the model-call
  meters and stops and reports before the tally reaches the cap.
- Each downloaded file is untrusted data in its own directory, read as bytes,
  never imported or run; only the manifest with each file's source, commit and
  SHA-256 is committed, in the manner of the M3 template corpus.

Not granted by the answers: a deploy update, a cloud action, a lock-file
change, a change of the shared M3 schemas, or any push, pull request or merge.
