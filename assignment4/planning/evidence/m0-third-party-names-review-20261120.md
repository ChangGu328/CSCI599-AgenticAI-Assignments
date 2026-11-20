<!-- Recorded at (UTC): 2026-11-20T08:17:15Z. Review by the evidence-addenda agent in the fix round of pull request 68; names are masked. The owner's decision on the reading of the personal-data rule is pending. -->

# Third-party names in Assignment 4: scan and recommendation

- Drafted at (UTC): 2026-11-20T06:51:29Z, by a model agent (Claude Opus 5.5) of the
  pull request 68 fix workflow, read-only toward the repository.
- Finding: `third-party-account-names-in-citations` (pull request 68 review,
  evidence-integrity lens, minor, unverified).
- Scope: every tracked file under `assignment4/` on branch `a4/m0-planning` at
  `ea8100e`: 159 files, the 79 ledger events included, read with
  `git show ea8100e:<path>` so that edits in progress in the working tree do
  not count.

## Method

1. URLs that carry an account: GitHub (also without scheme), raw GitHub
   content, gists, GitHub Pages, GitLab, Hugging Face (users, Spaces,
   community blog), HackMD, Medium (`@user` and user subdomains), dev.to,
   Substack, Hashnode, LinkedIn, X and Twitter, YouTube, Reddit, HackerNoon
   users, PyPI and npm users, Kaggle.
2. Every other URL: the 95 distinct hosts were read by hand for personal
   domains and author segments.
3. Repository paths of the form `owner/repo` written without a host.
4. Names in text: `et al.`, bylines ("by", "written by", "posted by",
   "author"), possessives of capitalized words (all of them listed and read),
   honorifics and course roles followed by a name, and every surname or handle
   found in steps 1 to 3 searched again outside URLs.
5. The owner's own identifiers (remote login, Git user name and address, home
   directory name), any e-mail address, the university domain, user paths and
   phone-like numbers: counted only, values never printed.

Each hit was checked again: the unmasked name occurs on the stated line of the
file at `ea8100e` (48 of 48).

Masking: `X[n]` is the first character `X` of the name and its length `n`; a
name of several words is masked word by word. Type: `I` an account or a
personal domain that is most likely an individual's, judged from the name form
only (no lookup was made with the host); `P` a person named in running text;
`O` an organization account whose name holds a personal name or handle; `U`
not known.

## Hits

48 hits of 29 distinct names in 7 files: 19 names of type I, 3 of type P,
2 of type O and 5 of type U.

| File | Line | Kind | Name | Type |
| --- | --- | --- | --- | --- |
| `planning/evidence/m0-design-gate-20261119.json` | 61 | GitHub Pages site of an account, in a URL | f[14] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 64 | dev.to account, in a URL | m[20] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 79 | author surname with 'et al.' in the publisher field | S[3] | P |
| `planning/evidence/m0-design-gate-20261119.json` | 79 | GitHub account, in a URL without scheme | h[12] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 333 | GitHub account, in a URL | K[8] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 443 | GitHub Pages site of an account, host named in text | s[13] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 443 | Medium account subdomain, in a URL | s[9] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 453 | GitHub account, as plain text | K[8] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 559 | GitHub Pages site of an account, in a URL | m[10] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 591 | GitHub owner in a repository path without host, publisher field | t[14] | O |
| `planning/evidence/m0-design-gate-20261119.json` | 693 | dev.to account, in a URL | a[6] | U |
| `planning/evidence/m0-design-gate-20261119.json` | 693 | dev.to account, in a URL | a[25] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 693 | dev.to account, in a URL | a[10] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 734 | dev.to account, in a URL | k[10] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 897 | HackMD account, in a URL | Y[10] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 927 | Cloudflare Pages site, in a URL | p[11] | U |
| `planning/evidence/m0-design-gate-20261119.json` | 936 | GitHub owner in a repository path without host | a[10] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 962 | author surname as a byline ('<name>'s <title>') | H[8] | P |
| `planning/evidence/m0-design-gate-20261119.json` | 962 | personal domain, in a URL | h[8] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 1003 | Hugging Face community-blog account, in a URL | 1[3] | U |
| `planning/evidence/m0-design-gate-20261119.json` | 1134 | GitHub account, in a URL | i[11] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 1134 | GitHub Pages site of an account, in a URL | a[8] | U |
| `planning/evidence/m0-design-gate-20261119.json` | 1134 | dev.to account, in a URL | a[25] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 1134 | Hugging Face Space owner, in a URL | P[12] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 1134 | personal domain, in a URL | s[13] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 1232 | GitHub account, in a URL | a[10] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 1330 | GitHub Pages account name inside a recorded search query | s[13] | I |
| `planning/evidence/m0-design-gate-20261119.json` | 1364 | GitHub Pages site of an account, host named in text | s[13] | I |
| `planning/evidence/m0-design-gate-20261119.md` | 33 | GitHub Pages site of an account, in a URL | f[14] | I |
| `planning/evidence/m0-design-gate-20261119.md` | 156 | dev.to account, in a URL | a[6] | U |
| `planning/evidence/m0-design-gate-20261119.md` | 156 | dev.to account, in a URL | a[25] | I |
| `planning/evidence/m0-design-gate-20261119.md` | 156 | dev.to account, in a URL | a[10] | I |
| `planning/evidence/m0-design-gate-20261119.md` | 161 | dev.to account, in a URL | k[10] | I |
| `planning/evidence/m0-design-gate-20261119.md` | 227 | Cloudflare Pages site, in a URL | p[11] | U |
| `planning/evidence/m0-design-gate-20261119.md` | 242 | GitHub account, in a URL | i[11] | I |
| `planning/evidence/m0-design-gate-20261119.md` | 242 | GitHub Pages site of an account, in a URL | a[8] | U |
| `planning/evidence/m0-design-gate-20261119.md` | 242 | dev.to account, in a URL | a[25] | I |
| `planning/evidence/m0-design-gate-20261119.md` | 242 | Hugging Face Space owner, in a URL | P[12] | I |
| `planning/evidence/m0-design-gate-20261119.md` | 242 | personal domain, in a URL | s[13] | I |
| `planning/evidence/m0-design-gate-20261119.md` | 250 | GitHub account, in a truncated URL | a[10] | I |
| `planning/evidence/m0-design-gate-review-20261120.json` | 27 | GitHub Pages site of an account, in a URL | f[14] | I |
| `planning/evidence/m0-design-gate-review-20261120.json` | 75 | dev.to account, in a URL | k[10] | I |
| `planning/evidence/m0-verified-facts-20261119.json` | 387 | GitHub account, in a raw-content URL | s[7] | I |
| `planning/evidence/m0-verified-facts-20261119.json` | 975 | GitHub account, in a raw-content URL | u[13] | O |
| `planning/evidence/m0-pr67-review-and-merge-20261120.json` | 33 | GitHub account in the Go module path of gitleaks | z[11] | I |
| `planning/evidence/m0-pr67-review-and-merge-20261120.json` | 131 | GitHub account in the Go module path of gitleaks (twice on the line) | z[11] | I |
| `planning/REQUIREMENTS.md` | 195 | full name of a person inside a verbatim quotation of the A4 handout | H[8] C[5] | P |
| `planning/decisions/0004-claimed-advanced-features-and-the-claim-rule.md` | 8 | handout rule name that may hold a person's name, quoted | P[4] | U |

Every hit except the last two cites, or records a search for, a public page,
a public repository or a public package. The two exceptions quote the
handout. All 48 hits are under `planning/`; 47 are in files under
`planning/evidence/` or `planning/decisions/`, which are immutable, and one is
in `planning/REQUIREMENTS.md`.

Organization accounts seen, not personal data and not counted above:
`a2aproject`, `langchain-ai`, `google`, `google-gemini`,
`google-agentic-commerce`, `GoogleCloudPlatform`, `microsoft`, `openai`,
`mastra-ai`, `run-llama`, `humanlayer`, `VectifyAI`, `vectorize-io`,
`pgvector`, `qdrant`, `aws-samples`, `aws-solutions-library-samples`,
`gitleaks`, `NousResearch`, `open-telemetry`, `protectai`,
`UKGovernmentBEIS`, `Arize-ai`, `NVIDIA`, `guardrails-ai`, `ServiceNow`,
`meta-llama`, `ai-safety-institute`, `redis-developer`, `567-labs`,
`wasilibs`.

The owner's data: no tracked file holds the owner's remote login, Git user
name, Git address, home directory name, a university address, a user path or
a phone-like number. The only e-mail-like strings are placeholders at
`example.com` and `example.invalid`. Commit messages and patches of the 15
commits on `origin/main..a4/m0-planning` that touch `assignment4/` hold none
of those identifiers either; only the Git author fields of each commit carry
the owner's name, as in every Git commit.

## Check of the finding

The finding holds in part and is incomplete.

- It holds: the design-gate record cites URLs under individual accounts and
  names authors, while its method (`m0-design-gate-20261119.json` line 10)
  says that personal names of authors are left out and that URLs are kept as
  citations of public pages. Two lines break the first half of that sentence:
  line 79 (S[3] `et al.`) and line 962 (an H[8] byline). The URLs are covered
  by the second half.
- One cited place is wrong: lines 1213 and 1214 cite the AWS organization
  account `aws-solutions-library-samples`, not an individual's account.
- It misses hits: the design-gate JSON record has account names and two
  personal domains on lines it does not cite (61, 64, 333, 443, 453, 559, 591,
  693, 734, 897, 927, 936, 962, 1003, 1330, 1364), and its Markdown copy on
  lines 33, 156, 161 and 227 besides the cited 242 to 250; the design-gate
  review, the verified-facts record and the PR 67 review also carry some;
  `REQUIREMENTS.md` line 195 and ADR 0004 line 8 quote the handout with a
  person's name or a rule name.
- It holds that none of this is the owner's data.

## Recommendation

### Are public citation URLs and published authors' names personal data under the rule?

The rule, `AGENTS.md` lines 174 and 175: no account names, e-mail addresses,
university identifiers, phone numbers or other real personal data in any file;
fixtures and demo data are synthetic.

Recommendation: no. A public citation URL of third-party work, and the name of
its author or publisher where the citation needs it, are bibliographic
references, not personal data in the sense of the rule. Keep them, and write
that reading into the rule. Reasons:

1. The rule protects real people's identifiers and contact data from being
   stored or published by this project: the owner's accounts and identity, and
   any real person used as data. Its own second half (fixtures and demo data
   are synthetic) and its neighbours (never connect a personal or university
   account, mailbox, calendar or contact list; the secret-handling rules) show
   that purpose. A citation stores nothing about a person beyond what the
   cited work publishes under that name.
2. The handout is the authority (`AGENTS.md`, Handout sources). It requires
   source citation (page 2) and, in Section 7 (page 10), an attribution comment
   with the source URL for every copied or substantially adapted piece of code,
   listed again in the process log. Code on GitHub, dev.to, Medium or GitHub
   Pages often sits under an individual's account. Read literally, the rule
   would forbid the attribution the handout requires; a repository rule cannot
   be read that way.
3. The licences of the cited code (MIT and Apache-2.0 appear in the records)
   require keeping the copyright notice, which names the author, when code is
   copied or adapted.
4. Exposure is small: the repository is private, and `planning/`, where all
   48 hits are, is outside the submission archive (ADR 0016, accepted by
   ADR 0018). The README and the slides will carry prior-art tables (T-OBJ-20,
   T-OBJ-21); the citation reading keeps them possible.
5. The coordinating agent already applied this reading: its scan for account
   names, e-mail addresses and user paths in the M0 delivery record
   (`m0-delivery-20261120.json` line 45) reported one hit, a mail-client
   product name, and not the citation URLs. Writing the reading down removes
   the ambiguity before a literal scan in M12, or a grader, applies the other
   reading.

Keep data minimal all the same: cite by title, publisher and URL; name a person
only where the citation needs it (a paper's authors, a quotation of the
handout); never record a person's contact details, a profile page or anything
about the person beyond the citation.

Suggested wording for the docs agent, after the rule in `AGENTS.md` (the docs
agent owns that file):

> A citation is not personal data in this sense: the public URL of a cited
> third-party work, and the name of its author or publisher where the citation
> or an attribution needs it, may appear in records, comments, the README and
> the slides. Cite by title, publisher and URL. Never record a person's contact
> details, a profile page or anything about a person beyond the citation.

### The design-gate method sentence

The sentence "Personal names of authors are left out" in
`m0-design-gate-20261119.json` line 10 is not true of lines 79 and 962. Under
the recommended reading this is an accuracy defect of the record, not a breach
of the rule. The record is immutable, so the correction goes into the next
record (the coordinating agent's record of this fix round, or a design-gate
addendum): the method sentence was not followed at lines 79 and 962, both
names are kept as citations of the works, and the URLs under individual
accounts are kept as its second clause says. The Markdown copy
(`m0-design-gate-20261119.md`) carries neither name.

### If the owner decides that names must go

Recorded files cannot lose them:

- Files under `planning/evidence/`, `planning/decisions/`, `planning/prompts/`
  and `planning/events/` are immutable once recorded. `workflow.py check`
  verifies the digest of every pinned file on every run, and inside Git it
  detects a committed event that was changed or deleted. An edit breaks the
  digest check; a deletion breaks the ledger.
- Published history is never rewritten and never force-pushed, so the names
  would stay in the history whatever happens to the working tree.

Compliant routes, in order of preference:

1. Recommended: leave every file as it is and add the citation sentence above
   to `AGENTS.md`. No file then breaks the rule, and nothing immutable is
   touched.
2. If the owner keeps the literal reading: an accepted decision record that
   names the recorded hits (by file and line, masked) as an exception, because
   they cannot be removed. It would also have to exempt attribution comments
   and the process-log attribution list, or the handout's attribution rule
   could not be met. That ends where route 1 starts, with more records.
3. `planning/REQUIREMENTS.md` line 195 is not immutable, but it quotes the
   handout word for word. Removing the name would misquote the authority or
   need an elision mark; keep it. ADR 0004 line 8 is immutable and quotes the
   handout's own rule name; keep it.

New records should follow the minimization rule above; where a record states a
method about names, the statement should be true of the record.
