# The Owner Allows the Upstream Docs Download for T-SRC-08

- Captured at (UTC): 2026-12-06T02:17:31Z
- Source: project owner, a reply in this M10 session to a question the agent
  asked there.
- Capture mode: faithful English translation from Chinese.
- Capture note: the reply arrived shortly before the capture time; its exact
  time is not known to this session.
- Milestone: M10 (release candidate); check T-SRC-08.
- Authority: explicit owner instruction. The reading below is the agent's
  interpretation.
- Working branch: `a4/m10-release-candidate`.

## Context given with the question

The download allowed earlier (`2026-12-06T012856Z-owner-chooses-the-narrow-redaction-mirror-and-allows-the-corpus-download.md`)
fetched the 23 locked distributions. A dry run of the T-SRC-08 comparison then
showed that 15 direct dependencies ship no examples in their distributions,
while their upstream repositories publish docs code and examples. T-SRC-08
compares the code with "the docs code and examples of each direct dependency at
its locked version", so "none published" would be untrue for them.

The agent listed the upstream files:
- each locked version has an exact tag, and the files are taken at the commit it
  names;
- docs and example files only (.py, .md, .rst, .ipynb, .txt under the docs and
  example directories; build tooling, tests and changelogs left out);
- 298 files, about 4.35 MB, from raw.githubusercontent.com in 14 repositories;
- 110 further files with the same paths are already in the downloaded
  distributions and are not fetched again;
- about half the bytes are notebooks;
- each file is checked against its git blob hash from the tree listing, kept
  outside the repository, read only as text and never run.

## Translated request

"Download allowed."

## Agent interpretation

- The 298 files of `m10-corpus/upstream-download-list.json` whose
  `in_extracted_sdist` is "absent" are downloaded now into a new folder outside
  the repository, each checked against its size and git blob hash. A file that
  does not match is not written and is reported.
- They become templates of the draft dependency corpus, with the raw URL at the
  pinned commit as their source, so that an attribution line could name it.
- langgraph-checkpoint-postgres ships no docs directory upstream. The code of
  its README in the downloaded distribution is used as its docs code.
- The corpus manifest, the T-SRC-08 run on the release-candidate tree and its
  decision record follow the M9 merge.
- Not part of this reply: any other download, a change to the lock or to
  `pyproject.toml`, a push, a pull request, a merge or a cloud action.
