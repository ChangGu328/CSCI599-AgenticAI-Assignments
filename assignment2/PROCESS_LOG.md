# Process Log

<!--
SKELETON ONLY. The owner writes this file in their own words (handout Section 5.5,
AGENTS.md, requirement SUB-08, check T-DOC-06). The agent wrote only the headings,
the placeholders, and the facts block below; it wrote no narrative.

Before submission:
1. Replace every [OWNER: ...] placeholder with your own text.
2. Delete the whole "Facts for the owner" section at the end, and this comment.
3. Keep 200 to 300 words in the four sections; the agent can count them for you.
-->

## AI tools used

[OWNER: name the AI tools you used, with versions only where you know them, and what
you used each one for. Include the attribution line for adapted code listed in the
facts below.]

## Development narrative

[OWNER: what worked, what did not, and where you got stuck, in your own words.]

## Verification narrative

[OWNER: how you tested beyond running the code, in your own words.]

## What I learned

[OWNER: what the AI tools could not do that you had to figure out yourself, in your
own words.]

## Facts for the owner (delete this section before submission)

Pointers to the records, so each statement you write can be checked. They are facts
from the repository, not suggested wording.

- **AI tools on record.** Every commit under `assignment2/` up to `c24925e` that has
  a co-author trailer names "Claude Opus 5.5" (162 commits; count with
  `git log c24925e --format=%b -- . | grep -c "Co-Authored-By: Claude Opus 5.5"`). The
  repository records no other development tool; add any you used. The models the
  application calls (Gemini, OpenAI, Anthropic, and the RAGAS judge) are part of the
  system, not development tools.
- **Adapted code to attribute here (T-DOC-08).** `src/state/firestore_saver.py`
  carries `# Adapted from https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint/langgraph/checkpoint/memory/__init__.py - same monotonic string versions as the reference saver.`
  It is the only "Adapted from" comment in the code at `c24925e`.
- **Your decisions** are recorded in `planning/prompts/` (labeled translations where
  you wrote in Chinese) and `planning/decisions/`. Examples: ADR 0003 (PEP corpus,
  three providers, Firestore memory), ADR 0004 (full marks over the deadline),
  ADR 0009 (own Firestore saver, after ADR 0008 corrected a package-license claim),
  ADR 0014 and ADR 0015 (chunking 1,600/200 and hybrid retrieval), ADR 0022 (grounded
  answers moved to the reasoning tier, lower Gemini thinking), ADR 0038 (reviewed
  Gitleaks baseline), ADR 0070 (M10 preparation in parallel).
- **Problems the records show** (each ADR has the details):
  - ADR 0008: an earlier statement that `langgraph-checkpoint-firestore` declared no
    license was wrong; the package is MIT licensed.
  - ADR 0022: the first live router run showed simple turns on one provider and
    Gemini spending most output on thinking (251 of 266 tokens on a streamed answer;
    the figure is in `planning/evidence/m3-completion-20261025.json`, not in the ADR).
  - ADR 0025 to ADR 0033: live M4 runs found stalls, Tavily failures inside
    successful results, HTTP 429 handling, and marker-regex issues, each fixed and
    rerun.
  - ADR 0037: 246 Gitleaks findings were digests of public test files in recorder
    events, not secrets.
- **Verification on record** (`planning/evidence/`):
  - M1: one live call per provider with the exact model IDs
    (`m1-online-probes-20261025.json`); the Firestore saver passed the official
    conformance suite on the emulator (`m1-firestore-saver-emulator-20261025.json`).
  - M2: an independently written retrieval question set, frozen before one run
    (`m2-t-rag-06-acceptance-20261025.json`: section hit rate 0.853, document hit
    rate 0.971).
  - M3: the offline decision matrix and ten bounded live routing scenarios
    (`m3-live-router-20261025T215144Z.json`, about USD 0.0045).
  - M4 and M5: live development suites and browser runs with real providers
    (`m4-live-verdict-20261027.json`, `m5-completion-20261027.json`).
  - Pending: the independently authored held-out suite (M6), the deployed checks (M8),
    and RAGAS (M9).
