# The Owner Sets the A-5 Case Set and Approves the Template Corpus Download

- Captured at (UTC): 2026-11-25T08:31:05Z
- Source: project owner, current conversation of the M3 session; two answers
  chosen in one question dialog.
- Capture mode: faithful English translation from Chinese. The agent wrote the
  questions, the options and their descriptions in Chinese; the owner chose one
  option of each.
- Capture note: the answers arrived shortly before this clock reading; their
  exact arrival time was not captured.
- Milestone: M3 (spike A-5 and checks T-GATE-51 and T-EVAL-11; check
  T-OBJ-12).
- Authority: explicit user decisions, in answer to the agent's questions.
- Working branch: `a4/m3-walking-skeleton` at `4de980e4`.

## Translated request

First question, translated: "A-5 (the thin agent beats the rules-only
baseline) now uses 24 cases from the generator's flag, which hold no case of
the superseding-amendment class at all (by the specification every case of
that class is multi-hop), while check T-EVAL-11 requires each of the five
classes with at least 4 cases. How should the case set be defined?" The options
were:

- "The 24 plus all 10 superseding-amendment cases (recommended)": 34 cases in
  all, meeting T-EVAL-11. On the existing development runs the thin agent
  reaches 26 of 34 (76.5 percent, gate at least 70) and the baseline 3 of 34
  (8.8 percent, gate below 50), so both pass. Risk: a margin of about 2 cases;
  if the official run loses more than 2, it falls below 70 percent; all 10 are
  taken with no choosing, and a decision record states why.
- "All 50 cases of the five classes": the most literal set, but the thin agent
  reaches only 32 of 50 (64 percent), below 70, so A-5 would fail (the plan's
  consequence is a redesign of the classes). Grading risk high.
- "Keep the 24 and change the check's wording": a decision record changes
  T-EVAL-11 to accept the 4 classes of the generator's flag; the thin agent is
  24 of 24. Grading risk high: the plan states five classes.

The owner's first answer, translated: "The 24 plus all 10 superseding-amendment
cases (recommended)"

Second question, translated: "T-OBJ-12 compares each service's first code with
the starter code of public samples by SHA-256, which needs these sample files
downloaded: a2aproject/a2a-samples (host agent), a2aproject/a2a-tck,
langchain-ai/langgraph tutorials (plan-and-execute, agentic RAG),
langchain-ai/agents-from-scratch, google-gemini/gemini-fullstack-langgraph-quickstart
and run-llama/template-workflow-extract-reconcile-invoice, about 20 to 40 source
files, under 2 MB in all, kept outside the repository (only the manifest and the
digests are committed). Approve?" The options were "Approve the download
(recommended)": fetched from GitHub at fixed commits into a build cache outside
the repository, which commits only the manifest (address, commit, SHA-256), at
no cost; and "Use only the locally installed packages": no download, so the
criteria on sample starters and the test kit server are only partly measured,
grading risk medium.

The owner's second answer, translated: "Approve the download (recommended)"

## Agent interpretation

Explicit in the owner's answers:

- The A-5 case set of the thin-slice gate is the 24 development cases that the
  generator flags plus all 10 development cases of the superseding-amendment
  class, 34 in all, run once for the thin agent and once for the baseline; a
  decision record states the rule and why.
- Download the starter files of the six named public repositories at fixed
  commits into a build cache outside the repository, under 2 MB in all, and
  commit only a manifest of addresses, commits and SHA-256 digests.

Agent reading, not the owner's words:

- The rule is a property of the gold (the flag, or the class C05), so the
  harness selects the set by a named option and the scorer reports the same
  set; no case is chosen by its result.
- The files fetched are the sample's starter and server modules that a service
  could have started from; anything larger than the stated bound is not
  fetched without asking again.

Not granted by the answers: any other download, a paid call, a change to the
generator or the gold, or any push, pull request or merge.
