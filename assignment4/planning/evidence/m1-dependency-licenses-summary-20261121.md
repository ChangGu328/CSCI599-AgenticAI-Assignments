# License Check of Every Locked Package (M1)

Written as a draft by the L1 agent and reviewed by the coordinating agent (see Coordinator review below); not reviewed by the owner; not legal advice. Checked on 2026-11-20 (recorded 2026-11-20T23:23:03Z) against uv.lock SHA-256 6da673be1e03b843... and pyproject.toml SHA-256 f31ba73ede09d7c1... in the M1 worktree (branch a4/m1-risk-spikes, head 6169ef0; the lock is untracked there). The full record is `planning/evidence/m1-dependency-licenses-20261121.json`.

Basis codes: M = metadata (PyPI JSON and wheel METADATA agree); P = license files packaged in the wheel; R(tag) = repository license files at that release tag, byte-identical to the packaged ones; S = sdist checked; H = repository head only (no release tag on GitHub); X = SPDX headers in the packaged sources; L = Linux x86_64 manylinux wheel inspected (license files identical to the macOS wheel, or for wrapt to its pure wheel); W = wheel downloaded because a marker excludes it from the local environment. Row order: the 15 direct dependencies of the groups first, then the 8 packages added by requested extras, then the 63 transitive packages in alphabetical order.

| package | version | group | license | basis |
|---|---|---|---|---|
| mypy | 2.4.1 | dev | MIT (with PSF-2.0 portions; bundled typeshed Apache-2.0 and MIT) | M P R(v2.4.1) L |
| ruff | 0.17.6 | dev | MIT (with MIT notices of ported tools) | M P R(0.17.6) L |
| a2a-sdk | 1.3.1 | spike | Apache-2.0 | M P R(v1.3.1) |
| google-auth | 2.62.2 | spike | Apache-2.0 | M P R(google-auth-v2.62.2) |
| google-genai | 3.3.0 | spike | Apache-2.0 | M P R(v3.3.0) |
| httpx | 0.28.1 | spike | BSD-3-Clause | M P R(0.28.1) |
| jsonschema | 4.26.0 | spike | MIT | M P R(v4.26.0) |
| langgraph | 1.2.21 | spike | MIT | M P R(1.2.21) |
| langgraph-checkpoint-postgres | 3.2.0 | spike | MIT | M P R(checkpointpostgres==3.2.0) |
| openai | 3.50.0 | spike | Apache-2.0 (vendored httpx_aiohttp: BSD-3-Clause) | M P R(v3.50.0) |
| psycopg | 3.3.9 | spike, world | LGPL-3.0-only | M P R(3.3.9) |
| pydantic | 2.14.3 | spike | MIT | M P R(v2.14.3) |
| uvicorn | 0.54.0 | spike | BSD-3-Clause | M P R(0.54.0) |
| pdfplumber | 0.11.10 | world | MIT | M P R(v0.11.10) |
| reportlab | 5.1.0 | world | BSD-3-Clause (bundled fonts: GPL-2.0-or-later with font exception, Bitstream Vera, proprietary notices) | M P S H |
| psycopg-binary | 3.3.9 | spike, world | LGPL-3.0-only (bundled client libraries under their own licenses, notices not shipped) | M P R(3.3.9) L |
| psycopg-pool | 3.3.3 | spike | LGPL-3.0-only | M P R(pool-3.3.3) |
| starlette | 1.10.0 | spike | BSD-3-Clause | M P R(1.10.0) |
| sse-starlette | 3.7.0 | spike | BSD-3-Clause | M P R(v3.7.0) |
| sqlalchemy | 2.1.8 | spike | MIT | M P R(rel_2_1_8) L |
| asyncpg | 0.32.0 | spike | Apache-2.0 | M P R(v0.32.0) L |
| greenlet | 3.5.6 | spike | MIT AND PSF-2.0 | M P R(3.5.6) L |
| requests | 2.34.2 | spike | Apache-2.0 | M P R(v2.34.2) |
| aiologic | 0.17.1 | spike | ISC | M R(0.17.1) X W |
| annotated-types | 0.8.0 | spike | MIT | M P |
| anyio | 4.16.0 | spike | MIT | M P |
| ast-serialize | 0.13.1 | dev | MIT (bundled ruff-crate notices: MIT) | M P L |
| attrs | 26.1.0 | spike | MIT | M P |
| certifi | 2026.10.23 | spike | MPL-2.0 | M P |
| cffi | 2.1.1 | spike, world | MIT-0 | M P L |
| charset-normalizer | 3.5.2 | spike, world | MIT | M P L |
| click | 8.5.1 | spike | BSD-3-Clause | M P |
| cryptography | 50.0.2 | spike, world | Apache-2.0 OR BSD-3-Clause (statically linked OpenSSL 4.0.3: Apache-2.0) | M P L |
| culsans | 0.11.0 | spike | ISC | M R(0.11.0) X W |
| distro | 1.9.0 | spike | Apache-2.0 | M P |
| google-api-core | 2.44.0 | spike | Apache-2.0 | M P |
| googleapis-common-protos | 1.76.0 | spike | Apache-2.0 | M P |
| h11 | 0.16.0 | spike | MIT | M P |
| httpcore | 1.0.9 | spike | BSD-3-Clause | M P |
| httpcore2 | 2.16.0 | spike | BSD-3-Clause | M P |
| httpx2 | 2.16.0 | spike (direct since the review) | BSD-3-Clause | M P R(v2.16.0) |
| httpx2-jsfetch | 1.0 | spike | BSD-3-Clause | M P W |
| idna | 3.20 | spike | BSD-3-Clause | M P |
| jiter | 0.19.0 | spike | MIT | M P L |
| json-rpc | 1.15.0 | spike | MIT | M P |
| jsonpatch | 1.47 | spike | BSD-3-Clause | M P |
| jsonpointer | 3.12 | spike | BSD-3-Clause | M P |
| jsonschema-specifications | 2025.9.1 | spike | MIT | M P |
| langchain-core | 1.8.0 | spike | MIT | M P |
| langchain-protocol | 0.0.21 | spike | MIT | M P |
| langgraph-checkpoint | 4.3.1 | spike | MIT | M P |
| langgraph-prebuilt | 1.1.1 | spike | MIT | M P |
| langgraph-sdk | 0.4.14 | spike | MIT | M P |
| langsmith | 0.14.17 | spike | MIT | M P |
| librt | 0.16.0 | dev | MIT (with PSF-2.0 portions) | M P L |
| mypy-extensions | 1.2.0 | dev | MIT | M P |
| opentelemetry-api | 1.45.2 | spike | Apache-2.0 | M P |
| orjson | 3.13.0 | spike | MPL-2.0 AND (Apache-2.0 OR MIT) | M P L |
| ormsgpack | 1.13.1 | spike | Apache-2.0 OR MIT | M P L |
| packaging | 26.3 | spike | Apache-2.0 OR BSD-2-Clause | M P |
| pathspec | 1.1.1 | dev | MPL-2.0 | M P |
| pdfminer-six | 20260107 | world | MIT (bundled Adobe CMap data: BSD-3-Clause) | M P |
| pillow | 13.0.0 | world | MIT-CMU (bundled libraries under their own licenses, notices shipped) | M P L |
| proto-plus | 1.29.0 | spike | Apache-2.0 | M P |
| protobuf | 7.36.2 | spike | BSD-3-Clause | M P L |
| pyasn1 | 0.6.5 | spike | BSD-2-Clause | M P |
| pyasn1-modules | 0.4.2 | spike | BSD-2-Clause | M P |
| pycparser | 3.12 | spike, world | BSD-3-Clause | M P |
| pydantic-core | 2.50.4 | spike | MIT | M P L |
| pypdfium2 | 5.15.2 | world | Apache-2.0 OR BSD-3-Clause (PDFium binary: BSD-3-Clause AND Apache-2.0 plus bundled-library licenses, shipped) | M P L |
| pyyaml | 6.0.3 | spike | MIT | M P L |
| referencing | 0.37.0 | spike | MIT | M P |
| requests-toolbelt | 1.0.0 | spike | Apache-2.0 | M P |
| rpds-py | 2026.9.1 | spike | MIT | M P L |
| sniffio | 1.3.1 | spike | MIT OR Apache-2.0 | M P |
| tenacity | 9.1.4 | spike | Apache-2.0 | M P |
| truststore | 0.10.5 | spike | MIT | M P |
| typing-extensions | 4.16.0 | dev, spike, world | PSF-2.0 | M P |
| typing-inspection | 0.4.5 | spike | MIT | M P |
| tzdata | 2026.6 | spike, world | Apache-2.0 | M P W |
| urllib3 | 2.8.0 | spike | MIT | M P |
| uuid-utils | 0.19.0 | spike | BSD-3-Clause | M P L |
| websockets | 17.4 | spike | BSD-3-Clause | M P L |
| wrapt | 2.5.2 | spike | BSD-2-Clause | M P L W |
| xxhash | 4.1.0 | spike | BSD-2-Clause | M P L |
| zstandard | 0.25.0 | spike | BSD-3-Clause | M P L |

## Coordinator review

- Reviewed at (UTC): 2026-11-21T00:40:29Z.
- After the draft, pyproject.toml declares httpx2 as a direct dependency of the spike group, because the A-3 tests build its error objects. The resolution did not change: the lock holds the same 86 packages at the same versions that the draft covers (checked by comparing the lock with the draft's package list), so only the digests of pyproject.toml and uv.lock differ from those the draft names.
- Current digests: pyproject.toml SHA-256 1d992c6a06549ef2794ab09c08b4b199a5affabac3e2acecbc5bb19918882d4e; uv.lock SHA-256 1bdacb0f13dc6635c9a2fd994423db600e11ed407d24b12f9438b4a7bd22735b.
- Spot check: httpx2 2.16.0, now a direct dependency, checked in three places: metadata License-Expression BSD-3-Clause; packaged LICENSE.md; repository pydantic/httpx2 at tag v2.16.0, LICENSE.md byte-identical to the packaged file (SHA-256 prefix 7e7d6dbaf7fe160d).
- Spot check: aiologic 0.17.1: metadata names ISC by classifier only; the repository x42005e1f/aiologic at tag 0.17.1 holds LICENSES/ISC.txt with the ISC text; the lock installs culsans, which needs aiologic, only on Python below 3.13, which is why the local environment lacks both.
- Spot check: reportlab 5.1.0: the installed wheel holds 48 files under reportlab/fonts, among them the Dark Garden font with its GPL and copying files, the Bitstream Vera fonts with their license, callig15, a test font and the Type 1 programs named in the draft.
- Verdict: No license forbids the project's use: import as a library by private coursework, installation into a private Cloud Run image, the lock file in the submission archive (ADR 0016). The notices missing from binary wheels matter only if an image or wheels are redistributed.

## Findings

1. Verdict: no blocker. No license in the lock forbids this project's use: importing the packages in private coursework, installing them into a private Cloud Run image, and naming them in the lock file inside the submission archive (ADR 0016). No locked package declares a GPL or AGPL license.
2. All 86 packages were checked. PyPI metadata equals wheel METADATA for every package. For the 23 direct and extra-added packages every packaged license file is byte-identical to the repository file at the release tag (22 packages), or, for reportlab, which has no release tag on GitHub, to the mirror's master branch and the 5.1.0 sdist.
3. aiologic 0.17.1 and culsans 0.11.0 (spike, Python < 3.13 only) name their license only by the ISC classifier and ship no license file; their SPDX headers and LICENSES/ISC.txt at the release tags resolve both to ISC.
4. Weak copyleft: psycopg, psycopg-binary and psycopg-pool are LGPL-3.0-only; certifi is MPL-2.0; orjson is MPL-2.0 AND (Apache-2.0 OR MIT); pathspec (dev only) is MPL-2.0. None imposes anything on private use, a private image or an archived lock file; obligations would start only if the image or wheels were distributed.
5. psycopg-binary bundles client libraries without any of their notices: on macOS libpq, OpenSSL 3.5.9, MIT Kerberos 1.22.2 and OpenLDAP; the Linux x86_64 wheel that Cloud Run would install adds Cyrus SASL (CMU license with an acknowledgment clause), the keyutils 1.5.8 library and libcrypt (both LGPL-2.1-or-later) and two libcom_err builds.
6. reportlab 5.1.0 (world) bundles fonts with other terms: Dark Garden under GPL-2.0-or-later with a font-embedding exception; Bitstream Vera; CALLIG15; a Noto test font (OFL-1.1 upstream); and Type 1 font programs carrying only Monotype and Adobe 'All Rights Reserved' notices with no license grant in the package. Suggested for M2: generate invoice PDFs with the standard fonts by name (not embedded) and assert in the world checks that no font program is embedded, so no font of unknown terms reaches the submission archive.
7. Other binary wheels that bundle third-party code without its notice: cryptography (OpenSSL 4.0.3 statically linked; the Apache-2.0 text is present, the OpenSSL notice and the Rust crates are not), cffi (libffi on Linux), xxhash (xxHash), zstandard (zstd 1.5.7), pyyaml (libyaml 0.2.5) and the Rust extensions pydantic-core, jiter, rpds-py, orjson, ormsgpack and uuid-utils (crates). Pillow and pypdfium2 ship complete notice sets. Every Linux wheel ships the same license files as its macOS counterpart (wrapt: as its pure wheel).
8. If an image is ever shared outside the owner's project, it needs a notices bundle and source pointers for the LGPL, GPL (font) and MPL components; a service image without the world group avoids the reportlab fonts.
9. The archived lock still lists the spike group (ADR 0016) unless that group is removed before the release.

## What the use contexts mean

The project uses these packages in three ways: (1) imported as libraries by private coursework code and its tests; (2) installed into a private container image that Cloud Run runs for the owner (the image stays in the owner's project); (3) named in the lock file (names, versions, URLs and hashes only, no package code) inside the submission archive (ADR 0016). Every license in the lock permits running and using the software for any purpose. The copyleft conditions of the GPL, LGPL and MPL attach to conveying or distributing copies, not to running the software or offering it over a network; only the AGPL adds a network clause, and no locked package or bundled library uses the AGPL. GPL-3.0 section 2, which LGPL-3.0 incorporates, also covers having others run covered works exclusively on one's behalf, as Cloud Run does for a private image, and the unmodified wheels keep their license texts inside the image. A lock file that lists dependencies distributes none of them: graders who reproduce the environment fetch the packages from the index under the packages' own licenses. So none of the copyleft or notice conditions recorded in this check is triggered while the image stays private and only the lock file is archived. This is a plain reading of the license texts, not legal advice.

## Not checked

- Licenses of the Rust crates compiled into pydantic-core, jiter, rpds-py, orjson, ormsgpack, uuid-utils, cryptography, ruff and ast-serialize: crate metadata lives on crates.io, outside the allowed network.
- The licenses of keyutils, glibc's libcrypt and e2fsprogs' libcom_err (bundled in the psycopg-binary Linux wheel) are stated from general knowledge; their projects are not hosted on GitHub.
- Cyrus SASL, OpenLDAP and PostgreSQL license files were read on GitHub default branches, not at the bundled versions; OpenSSL 3.5.9, OpenSSL 4.0.3 and krb5 1.22.2 were read at their release tags.
- reportlab's official Mercurial repository (outside the allowed network); its GitHub mirror has no 5.1.0 tag, so the mirror's master branch and the 5.1.0 sdist stood in for the tag.
- Source distributions other than reportlab's.
- musllinux, Linux aarch64, Windows and free-threaded wheels; a Python 3.12 image would add culsans, aiologic and wrapt, whose pure wheels and wrapt's cp312 manylinux wheel were inspected.
- Data files vendored by pure-Python packages were traced only where a license file or notice pointed to them (certifi's CA bundle, pdfminer.six's CMaps, tzdata, reportlab's fonts); for example the JSON Schema metaschemas in jsonschema-specifications were not traced to their upstream license.
- Legal interpretation: this draft records facts and a plain reading of the license texts; it is not legal advice.

## Network

Only pypi.org, files.pythonhosted.org, api.github.com (unauthenticated, 22 core requests, 20 of 60 left at the end, never exhausted) and raw.githubusercontent.com were contacted. Nothing was installed from a download.
