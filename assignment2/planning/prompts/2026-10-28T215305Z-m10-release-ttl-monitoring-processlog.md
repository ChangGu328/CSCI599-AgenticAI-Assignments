# Owner Decisions: M10 Release Steps, Firestore TTL Policy, Grading Monitoring, PROCESS_LOG Draft

- Captured at (UTC): 2026-10-28T21:53:05.216Z, the time of the owner's answers in the
  coordinating session.
- Source: the project owner, answering four questions directly in the coordinating
  session.
- Capture mode: the questions were in English. The owner selected English options
  for questions 1 to 3. For question 4 the owner wrote free text in Chinese; the
  coordinator's translation is below.
- Relevant milestone: M10 (release and submission).
- Basis: M10's head 5115b85 report and its note
  `m10-owner-todo-and-open-items-958adae.md`.

## Question 1: M10's release steps

The question asked for approval of three things:
- M10's push, PR and merge, after M10's checks plus the coordinator's quick check, as
  with M8 and M9;
- the release-day check: one /health read plus one RAG question, about USD 0.01-0.05;
- one read-only look at the serving revision's labels, for the release manifest.

Selected: "Approve all three (Recommended)". The option said:
- the terms are the same as for M8 and M9: a merge commit locked to the head, and only
  that branch pushed;
- the coordinator stops and asks if anything fails;
- the live check and the label read run once, on release day, after PROCESS_LOG is
  committed and the final ZIP is built.

Not selected: "Ask me for each".

## Question 2: Firestore TTL policy

The question said conversations carry a 30-day `expire_at`, and /health says they
expire after 30 days, but no Firestore TTL policy exists, so nothing is deleted.

Selected: "Create it (Recommended)". The option said:
- one gcloud command on the A2 conversation collection makes the 30-day claim true;
- it costs next to nothing and can be reversed;
- it touches nothing of A1.

Not selected: "Leave it disclosed".

## Question 3: monitoring through grading (audit G34)

Selected: "Uptime check + alert (Recommended)". The option said:
- M10 creates a Cloud Monitoring uptime check on /health that requires status ok;
- the check stays within the free tier and has no chat or LLM cost;
- the owner adds their own email as the alert channel in the console, about 2
  minutes, so no agent handles the owner's address.

Not selected: "No monitoring".

## Question 4: PROCESS_LOG.md

The options were:
- "Edit it in M10's folder";
- "Send the text here".

The owner wrote in Chinese instead. Coordinator's translation: "First draft a
PROCESS_LOG for me directly, concise, covering the key points enough to meet the
grading requirements."

What the coordinator does:
- It drafts the file from facts in the repository records only, with no invented
  experiences. The draft's lines are verifiable against the ADRs and evidence.
- The "What I learned" section states recorded facts: what the owner did that the
  agents could not, and the owner's recorded decisions. Its last sentence is a lesson
  the owner must confirm.
- It gives the draft to the owner to review and revise.
- M10 commits only the text the owner confirms, verbatim, and only after that
  confirmation.

## Why this record is outside the repository

The coordinator does not commit. M10 commits this record unchanged before it acts on
it.
