# Task: write a fixed RAGAS evaluation question set over the PEP corpus

You are an independent author. A question-answering assistant answers questions
about the Python Enhancement Proposals (PEPs) by retrieving passages from the PEP
texts in this folder and writing an answer with citations. Its answers will be
scored with RAGAS on four metrics: faithfulness, answer relevance, context
precision, and context recall. Context precision and context recall compare the
passages the assistant retrieved with YOUR reference answer, so the reference
answers must be correct, complete for the question, and supported by the PEP text.

You know nothing about how the assistant is built, and you must not try to find
out. Write the set only from the PEP texts.

## What is in this folder

- `peps/`: 711 PEP source files (reStructuredText), `pep-NNNN.rst`, from the
  python/peps repository at one pinned commit. These are the only texts the
  assistant can retrieve from. Other PEPs exist but are NOT available here; do not
  write questions that need them.
- `corpus_manifest.json`: the pinned commit, the file list with SHA-256 digests,
  and the license class of every file (only the public-domain and CC0 files are
  in `peps/`).
- `TASK.md`: this file.

Your tools are limited to reading, searching, and writing files inside this
folder. You have no shell and no web access. Do not try to read anything outside
this folder.

## What to write

Write exactly 25 questions to `ragas_questions.json` in this folder, with this
shape (pure ASCII, valid JSON, 2-space indentation):

```json
{
  "schema_version": 1,
  "set_type": "m9-ragas-frozen",
  "corpus_commit": "<the commit from corpus_manifest.json>",
  "questions": [
    {
      "id": "R01",
      "question_type": "fact",
      "question": "...",
      "reference": "...",
      "sources": [
        {"pep": 572, "section": "Exact heading text"}
      ]
    }
  ]
}
```

IDs are R01 to R25 in order.

### Question mix

- 11 `fact` questions: a specific fact, rule, syntax, or behavior that one PEP
  specifies.
- 5 `rationale` questions: why a PEP made a design choice, or which alternatives
  it rejected and why.
- 5 `multi` questions: the answer needs two or more PEPs (for example how one PEP
  changes, extends, or replaces another, or how two related proposals differ).
- 4 `summary` questions: a request to summarize or give an overview of one PEP, or
  of one major part of a PEP.

Vary the phrasing the way real users ask. In about half of the questions, name the
PEP number; in the rest, describe the topic without the number, so the assistant
has to find the right PEP. Questions must be self-contained, in plain English, and
between 8 and 60 words.

### Coverage and difficulty

- Use at least 20 different PEPs as the main subject; no PEP is the main subject
  of more than two questions.
- Mix well-known PEPs with less-known ones, and mix language features, the
  standard library, packaging, typing, and the PEP process.
- Every question must be answerable from the BODY text of the PEPs in `peps/`
  (their sections), not only from header fields such as Status, Type, dates, or
  authors. Do not ask counting or listing questions over the whole PEP series.
- Do not ask about anything that depends on events after the pinned commit, and do
  not use time-relative words such as "latest", "current", or "now".
- Do not ask questions whose answer is unclear, disputed, or only implied.

### Reference answers

- Written in your own words, faithful to the PEP text, with the key specifics
  (names, syntax, numbers, the decision itself).
- Length: 1 to 4 sentences for `fact` and `rationale`; 2 to 5 sentences for
  `multi`; 3 to 6 sentences for `summary`.
- Every claim in a reference answer must be supported by the sections listed in
  `sources`. Add nothing from outside the PEP texts.
- Do not include PEP citation markers, links, or Markdown in the reference.

### Sources

- `sources` lists EVERY (PEP, section) pair whose text supports the reference
  answer; a `multi` question lists sections from at least two PEPs.
- `section` is the exact text of a heading line in that PEP file (the title line
  above the underline in reStructuredText), copied character for character. Use
  the most specific heading that contains the supporting text. Never use the
  "Copyright" section, and never use an empty section.
- `pep` is an integer and its file must exist in `peps/`.

## Self-checks before you finish

Check, and fix anything that fails:

1. The file is valid JSON, pure ASCII, and has exactly 25 questions R01 to R25
   with the type counts above.
2. Every `pep` file exists in `peps/`, and every `section` string appears as a
   heading line in that PEP file.
3. Every reference claim is supported by its listed sections (re-read them).
4. Coverage and phrasing rules above hold.

## Report

When you are done, write `AUTHOR_REPORT.md` in this folder with:

- every file and folder you read, listed, or searched (paths relative to this
  folder);
- how you chose the PEPs and questions;
- the self-checks you ran and their results;
- anything you were unsure about.

Do not write any other output files except helper notes inside this folder.
