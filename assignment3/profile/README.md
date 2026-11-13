# Personalization Profile

These are the Hermes workspace configuration files that make the assistant
specific to one user. Hermes reads them from its home directory (`HERMES_HOME`)
when a session starts and places them in the system prompt.

| File | Installed as | Purpose |
| --- | --- | --- |
| `SOUL.md` | `SOUL.md` | The assistant's persona and behaviour rules (the assistant is called Fennel). |
| `memories/USER.md` | `memories/USER.md` | What the assistant knows about the user: communication style, people, schedule preferences. |
| `memories/MEMORY.md` | `memories/MEMORY.md` | The assistant's own working notes: projects, tools and workflows, recurring commitments, places. |
| `PROBES.md` | not installed | The three probe questions used to check that the profile shapes answers. |
| `README.md` | not installed | This file. |

## Everything here is fictional

The user (Juniper Vale), the people around her (Dr. Osric Pell, Tavi Brandt,
Wren Okafor), the Coastal Sensing Lab, the Quillmere Institute, the town of
Port Saffron, Project Lanternfish and every other name, place and commitment in
these files are invented for this assignment. No file contains an email
address outside the reserved example domains, a phone-shaped number, a
home-directory path or the school mail domain: `tests/test_profile.py` and
`tests/test_synthetic_data.py` check those identifier shapes mechanically. No
test can show that an invented name does not also belong to a real person;
that stays a review item.

## How the files are installed

```sh
python -m a3_state seed [--profile-dir DIR]
```

The seed command (`src/a3_state/seed.py`) copies each of the three installed
files into `HERMES_HOME` only where that file is absent. A file that already
exists is left exactly as it is and reported as `kept`, so memory that the
assistant has learned, or that a restore brought back, is never overwritten.
Each copy is written to a temporary file beside the target, flushed to disk and
then published under the final name without replacing anything. Directories are
created with mode 0700 and files with mode 0600. A missing profile directory or
a missing source file is reported in the log and in the returned report; the
command still exits with status 0.

The profile directory is this directory by default. The environment variable
`A3_PROFILE_DIR` or the `--profile-dir` option selects another one.

Order at boot: restore from the bucket first, then seed, then the Hermes
gateway. The seed therefore runs before Hermes can write its own default
`SOUL.md`, and it fills in only what the restore did not bring back. If a
`SOUL.md` is already present, including the Hermes default template, the seed
keeps it; it does not guess whether a file is a default.

## Hermes character limits

Hermes v0.22.7 limits the built-in memory files by character count:
`memories/USER.md` to 1375 characters and `memories/MEMORY.md` to 2200
characters (its defaults `user_char_limit` and `memory_char_limit`). Entries in
a memory file are separated by a line holding only the section sign (code point
U+00A7). Each seeded file is a single entry, contains no section sign, is pure
ASCII, and stays well below its limit (under 1300 and under 2000 characters) so
that the assistant has room to add what it learns. `SOUL.md` has no such limit
in the memory tool; it is kept under 4000 characters to leave the prompt small.

## Probe questions

The full records, with the supporting phrase for each, are in `PROBES.md`.

1. "What temperature unit do I want in a weather report?" Expected: Celsius.
2. "Who is my project partner on Lanternfish?" Expected: Tavi Brandt.
3. "Can you book me a meeting at 09:00 on Monday?" Expected: the assistant
   points out the preference for no meetings before 10:00 and offers a slot at
   10:00 or later instead of booking silently.

## Hardware accommodation

No hardware-accommodation note is included, because the owner's laptop ran
Gemma 4 E2B in the M1 checks. This statement still needs the owner's
confirmation.
