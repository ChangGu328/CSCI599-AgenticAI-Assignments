# The Owner Approves the Embedding Lock Change, the Weights Download and Their Pull Request

- Captured at (UTC): 2026-11-25T05:42:39Z
- Source: project owner, current conversation of the M3 session; one answer
  chosen in a question dialog.
- Capture mode: faithful English translation from Chinese. The agent wrote the
  question, the options and their descriptions in Chinese; the owner chose one
  option.
- Capture note: the answer arrived shortly before this clock reading; its exact
  arrival time was not captured.
- Milestone: M3 (spike A-6, check T-GATE-14; plan Section 8, the embedding
  weights pinned by SHA-256 in the desk image; plan Section 11.3, one lock
  change per branch; ADR 0032 and ADR 0051, item 3).
- Authority: explicit user decision, in answer to the agent's question.
- Working branch: `a4/m3-walking-skeleton` at `4763303b`.

## Translated request

The agent's question, translated: "A-6 (one of the M3 thin-slice gates) needs
an in-process embedding model. The plan: one lock-file change on a new branch
a4/m3-lock-embeddings, adding onnxruntime, tokenizers and numpy (with a license
review), as a small pull request that merges first; then download the pinned
embedding weights, the ONNX version of all-MiniLM-L6-v2 (about 90 MB,
Apache-2.0), from Hugging Face, pinned by SHA-256 and built into the desk image,
with no network access at run time. Approve?" The options were "Approve the
download and push, open the PR and merge after CI passes (recommended)", "Approve
only the download and local development; ask me again before the PR" and "Use a
hosted embedding model instead". The recommended option's description stated
the grading risk (A-6 is an M3 exit line; without it only a decision record
moving to a hosted model, paid and off plan, remains) and the technical risk
(medium-low: the desk image grows by about 100 MB; onnxruntime has ready wheels
for Cloud Run's Linux x86_64; the lock change gets the license review of ADR
0032 and conflicts with no other branch).

The owner's answer, translated: "Approve the download and push, open the PR and
merge after CI passes (recommended)"

## Agent interpretation

Explicit in the owner's answer:

- Make the lock change on its own branch `a4/m3-lock-embeddings` (onnxruntime,
  tokenizers, numpy), push it, open its pull request and merge it after the
  workflow "Assignment 4 offline verification" passes on its exact head.
- Download the ONNX weights of all-MiniLM-L6-v2 from Hugging Face, pin them by
  SHA-256 and ship them in the desk image.

Agent reading, not the owner's words:

- The license review of ADR 0032 covers every package the lock adds and the
  weights' license; the push gate of `AGENTS.md` runs before the push; the
  merge is a merge commit locked to the head the workflow passed.
- If the lock resolves packages the question did not name (their own
  dependencies), they are reviewed the same way and named in the pull request;
  a package beyond onnxruntime, tokenizers, numpy and their dependencies needs
  the owner again.
- The weights file is fetched once, kept outside the repository's text files
  as a pinned artifact of the image build, and never at run time.

Not granted by the answer: any other push, pull request or merge, a hosted
embedding model, or a paid call.
