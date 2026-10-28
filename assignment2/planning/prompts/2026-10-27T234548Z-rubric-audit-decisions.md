# Owner Decisions after the Rubric Gap Audit: Pre-Freeze Changes, Parallel M9a and M10 Preparation, Submission Timing

- Captured at (UTC): 2026-10-27T23:45:48.676Z, the time of the owner's answers in the
  coordinating session.
- Source: the project owner, answering three questions directly in the coordinating
  session. The questions came after the coordinator's read-only rubric gap audit of
  main d528e58 (`rubric-gap-audit-d528e58-20261027.md`, sha256
  286fd1526ccc0854361be74c3676594aa16d3f416dece2d0c0b7beaf25d95c4f).
- Capture mode: the owner selected options written in Chinese. This is a reviewed
  English rendering of the questions and the selected options.
- Relevant milestones: M6 (question 1), M9 and M10 (question 2), and submission
  (question 3).

## Question 1: which grader-visible code changes to make before the M6 freeze (multi-select)

The question said these must land before the M6 freeze, or the held-out run is void.
The owner selected all four options:

1. "Mark the loop guard only when tools are really wanted" (audit G1, G68). Today an
   answer is marked "partial", with an internal setting name, whenever an agent uses
   all 3 tool rounds. The page's own real-time example ended this way in both live
   runs. The change records not-run tool calls and the notice only when the model
   still asks for tools in the last round. The guard stays visible (ADR 0025), and
   no cost is added.
2. "Summary Agent supports URLs and pasted text" (G70, G78). The Summary Agent gets
   `tavily_extract`, so it can summarize a URL the user gives, and it may summarize
   pasted text, cited as user-provided content. Stated risks: an M4 agent-tool change
   with possible regressions, and 1 Tavily credit per extraction.
3. "A page reload continues the session" (G60, plus G23, G31 and G67). The session ID
   is kept in sessionStorage, and after a reload the conversation is restored from
   Firestore. Reset still starts a new session. Stated risk: a history-reading
   endpoint and page changes, a medium-sized change.
4. "Lenient rate and spend limits on the public endpoint" (G84). About 60 turns per
   hour per IP, plus a daily total ceiling computed from trace costs, with a clear
   message when either is exceeded. Stated risk: limits that are too tight would block
   graders who share an IP, so they must stay lenient.

## Question 2: start M9a and M10 preparation now, in parallel?

The question said:
- RAGAS is the only RAG (20 points) full-credit clause not yet done. It needs no live
  URL, yet the linear plan starts it after M8.
- The Section 5 documents also sit after M8.

Selected: "Start both M9a and M10 preparation". The option said:
- **M9a:** an independent agent writes the frozen RAGAS question set with reference
  answers. The runner is changed to go through the graph path the deployed system
  runs. It runs once locally after the M6 freeze; that run is paid, and its budget is
  reported first. Live latency and cost measurement stay after M8.
- **M10 preparation:** `architecture.md` is assembled from the sections. The README
  is rewritten, adding pip usage and the steps to rebuild the index from the ZIP. A
  packaging tool is built.
- This needs a plan-change ADR.
- Stated risks: more sessions and more merges. The documents must be checked again in
  M10 against the final behavior.

Not selected: "Only M9a", and "Neither".

## Question 3: submission timing

The question said:
- About 7 hours remain before the recorded due time (06:59Z, 23:59 PDT).
- None of the Section 5 deliverables exists yet.
- Under ADR 0004 the due time does not change scope. When and how to submit is the
  owner's decision.

Selected: "Decide closer to the due time". The coordinator reports the exact state to
the owner around 05:30Z, and the owner decides then.

Not selected: "Use grace days and submit when everything is done", and "Submit a
snapshot before the due time".

## Why this record is outside the repository

The coordinator does not commit. The M6 work unit commits this file unchanged, since
question 1 is M6 scope. The M9 and M10 work units each commit an identical copy at the
same path before they act, so the copies merge cleanly.
