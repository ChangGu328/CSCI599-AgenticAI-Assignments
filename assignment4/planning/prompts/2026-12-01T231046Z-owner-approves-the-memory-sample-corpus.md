# The Owner Approves the Download of the Memory Samples

- Captured at (UTC): 2026-12-01T23:10:46Z
- Source: project owner, a button answer in the M8 session.
- Capture mode: verbatim; the owner chose a button whose label is English. The
  message above the button, written by the agent in Chinese, is translated.
- Capture note: the answer arrived shortly before this clock reading.
- Milestone: M8 (check T-OBJ-09).
- Authority: explicit owner decision.
- Working branch: `a4/m8-vendor-wiring` at `c045da45`.

## Translated request

The question the M8 session asked: "Download the public memory samples (free,
under 8 MB) for T-OBJ-09?" The buttons were "Yes, download" and "Not now". The
owner's answer, verbatim: "Yes, download".

The message above the question, translated: the files go only into the
Git-ignored build/ directory, the repository commits only a manifest with
SHA-256 digests, nothing is run and nothing costs money. Files of repositories
at fixed commits: memory-agent and memory-template (all Python source, about 25
KB), langmem (memory guides and examples, about 80 KB), agents-from-scratch
(memory notebook and the Gmail version, about 130 KB), langchain-academy
(module 5, about 1.5 MB), adk-python (memory samples and services, about 210
KB), openai-cookbook (3 notebooks, about 190 KB), mem0 (examples and the core
in mem0/memory, without the repeated plugin copies, under 1 MB). Web pages: the
memory documentation and articles that the design-gate record lists, about 20
pages, code blocks only. Total expected under 8 MB. The LedgerMind code link
could not be opened at the time, and the Zep/Graphiti repository has no sample
with memory in its file name, so those two are compared through their pages
only. Risk of not downloading: T-OBJ-09 compares with every named sample, so it
could not pass and M8 could not be accepted.

## Agent interpretation

- The listed files and pages may be fetched without credentials, with a generic
  client name, up to 8 MB in all. A page that does not answer is recorded as
  not included, with the reason, and no other address takes its place.

Not granted: any other download, the paid attack run, any push, tag push, pull
request, merge, paid call or cloud action.
