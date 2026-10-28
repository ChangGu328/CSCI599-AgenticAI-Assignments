# Deployment

This section covers the container image (M7). The Cloud Run deployment
(`deploy.sh`, M8) is added when M8 delivers it. Design decisions: ADR 0051, with the
review fixes and corrections in ADR 0055. Status: the M7 gate passed on the code
merged with M6 (`35da874`), on linux/arm64 and linux/amd64, and keyed run B
passed all 8 chat turns with real providers
(`planning/evidence/m7-completion-20261028.json`). After the page fixes reached
`main`, the checks that depend on the image content passed again on linux/arm64
at `330c0f7` (`planning/evidence/m7-completion-addendum-20261028.json`). Nothing is
deployed.

## The image

`Dockerfile` follows handout Section 4.2:

| Property | Value |
| --- | --- |
| Stages | `build` (installs dependencies into `/opt/venv`) and `runtime` |
| Base | `python:3.13-slim`, pinned by the digest of its multi-platform index (linux/amd64 and linux/arm64) |
| Dependencies | `requirements.txt` only (the hashed export of `uv.lock`), installed with `--require-hashes --only-binary=:all:`, then `pip check` |
| User | `app`, uid and gid 10001 (non-root) |
| PID 1 | `tini` (pinned Debian package), `ENTRYPOINT ["/usr/bin/tini", "-e", "143", "--"]` |
| Command | `exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8080}" --timeout-graceful-shutdown 4` |
| Port | Cloud Run's `PORT` (8080 when unset); `EXPOSE 8080` |

What the image contains under `/app`:

- `main.py`, `src/`, and `static/` (owned by root, so the app cannot change its
  own code or page);
- `chroma_index/`, the baked vector index (D4), owned by the runtime user,
  because Chroma opens every index file for writing even when it only reads;
- `data/generated/peps.sqlite` and `data/generated/index_manifest.json`, the
  metadata database (opened read-only) and the build manifest that the warm-up
  compares with the index;
- `data/corpus/manifest-v2.json`, the tracked chunk plan, so the index can be
  checked inside the image.

It contains no `.env`, keys, tests, planning records, scripts, or
`node_modules`. Credentials reach the container only as environment variables at
run time.

## Build context and Cloud Build upload

- `.dockerignore` is an allowlist: it excludes everything, lets back in only what
  the Dockerfile copies, then excludes again every credential, local-environment,
  raw-output, and cache pattern of `.gitignore` (env, PEM, and key names in any
  letter case), at any depth.
- `.gcloudignore` is an allowlist for `gcloud builds submit`. Without it, gcloud
  would follow `.gitignore` and leave out `chroma_index/` and `data/generated/`,
  and the image built in Cloud Build would have no index. Its rules start with
  `/`, because gcloud, unlike git, matches a pattern without one at any depth.
  The file protects the upload only while gcloudignore is enabled (the default) or
  `--ignore-file=.gcloudignore` is passed, so M8's `deploy.sh` passes that flag.
  Check the upload list locally (no cloud call) with:

  ```sh
  gcloud meta list-files-for-upload .
  ```

## Build and run locally

The image needs the generated index and metadata database in this directory (see
"Run the app locally" in the README). From this directory:

```sh
docker build -t csci599-a2:local .
docker run --rm -p 127.0.0.1:8080:8080 csci599-a2:local
```

Then open <http://127.0.0.1:8080/>. Without credentials the app still starts and
`/health` reports what is missing. To pass credentials, keep them in `.env` (never
in the image) and add `--env-file .env` to `docker run`.

## Streaming through Cloud Run

The D8 spike (ADR 0052, evidence `planning/evidence/gcp-prep-d8-spike-20261027.json`)
ran a throwaway FastAPI 0.162.0 and uvicorn 0.54.0 service on Cloud Run in
`us-west2`. It used the app's stream headers and keep-alive comment, and the same
`exec uvicorn ... --port ${PORT:-8080}` command shape as this image, but served
with h11 on asyncio, while this image serves with httptools on uvloop (both are
installed as chromadb dependencies). Results:

- Every SSE frame arrived as it was produced, over HTTP/2 and HTTP/1.1, for GET and
  for POST with a JSON body. Arrival gaps matched the server's intervals with a
  constant delay.
- A stream that was silent for 25 seconds, with a keep-alive comment every 10
  seconds, stayed open.
- `Cache-Control: no-cache, no-store, no-transform` and `X-Accel-Buffering: no`
  reached the client unchanged.

So no extra configuration against response buffering was needed for the spike's
server stack. M8's live T-UI-06 check is the proof for this image.

## Shutdown on Cloud Run

Cloud Run sends SIGTERM, then SIGKILL 10 seconds later. `tini` is PID 1 and passes
the signal to uvicorn. During the first seconds after start, before uvicorn has a
handler, the signal ends the process at once. After that, uvicorn gives open
requests 4 seconds, then cancels what remains and runs the app's lifespan cleanup.
A cancelled chat stream's own cleanup is bounded at 5 seconds, so even that case
ends before the SIGKILL. A stream open at SIGTERM should end with an `error` frame
(`server_shutting_down`) and `done`; that is M6's fix (K8), checked by the
`stream-at-sigterm` scenario (at the gate the stream ended 0.26 s after SIGTERM on
linux/arm64). With `tini -e 143`, uvicorn's re-raised SIGTERM exits with code 0.

## Size, memory, and start time (local, M7 gate)

Measured on this Mac with the native linux/arm64 image under `--memory 1g --cpus 1`
at the M7 gate (`planning/evidence/m7-gate-*-20261028.json`), while other work ran
on the same machine. Cloud Run runs linux/amd64 and is measured again in M8; the
amd64 image runs here under emulation, so its timings are not representative.

| Measure | Value |
| --- | --- |
| Image, compressed layers (what a registry stores) | about 542 MB (517 MiB) for linux/arm64; about 550 MB (525 MiB) for linux/amd64 |
| Files in `/app` | 298 MB, of which the index is 267 MB; `/opt/venv` 1.1 GB uncompressed |
| Cold start to the first `/health` 200 (from `docker run`) | 2.3 to 5.2 s; warm-up done 2.5 to 6.4 s after `docker run` |
| Idle memory, index loaded in place | 237 to 250 MiB (95 to 109 MiB with no OpenAI key, when the index is not opened yet) |
| Idle memory, read-only index copied to a tmpfs `/tmp` | 484 MiB |
| Peak during the 8 real turns of keyed run B | 377 MiB (process only) |
| Peak during a turn with no reachable provider (not a real turn) | 235 to 248 MiB; 370 MiB with all three provider keys configured (their SDKs load) |
| Charged memory: process plus the writable layer (index copy-up, 254 MiB) | 489 to 631 MiB (631 MiB in keyed run B); 541 MiB in the read-only case (its copy is in tmpfs) |
| Stop after SIGTERM | 0.13 s during startup; 0.35 to 0.54 s when idle; 0.59 s with an open stream |

Chroma opens every index file for writing, so the first open copies the whole
index (about 254 MiB) into the container's writable layer. On Cloud Run that layer
is in memory, so the run checks add the writable layer to the measured memory and
require the total to stay under 1 GiB.

## Container checks

`scripts/verify_container.py` needs only the Python standard library (plus
Docker, and `uv`, `gcloud`, and `gitleaks` for some checks). Each command prints
a JSON report and can write it to a fresh evidence path with `--report`.

```sh
python3 scripts/verify_container.py contract                      # T-CON-01, no Docker
python3 scripts/verify_container.py context                       # build context and upload
python3 scripts/verify_container.py image --image csci599-a2:local # contents and secret scan
python3 scripts/verify_container.py suite --image csci599-a2:local # tests inside the image
python3 scripts/verify_container.py run --image csci599-a2:local --scenario no-keys
```

- `image`: the configuration, history, and labels; the forbidden-path rules on the
  final filesystem and on every layer; ownership; the code and data identical to
  this directory; the installed packages equal to the pins of `requirements.txt`;
  and a Gitleaks scan with no file left out. Files Gitleaks skips by name or by
  content type (SQLite, executables, archives) are scanned as text, and a
  self-test proves the scan finds fake keys inside such files.
- `suite`: `verify_index` and the application test suite inside the image, as the
  runtime user with no network, on the image's own platform.
- `run`, scenarios: `no-keys`, `read-only` (read-only root filesystem with a tmpfs
  `/tmp`), `read-only-no-tmp`, `tavily-unreachable`, `no-network` (its turn is sent
  from inside the container), `port-9090`, `sigterm-during-startup`,
  `stream-at-sigterm`, and `keys`. Each one runs with `--memory 1g --cpus 1`. Every
  captured text is checked for leaks (Gitleaks, a Tavily-key pattern, the sentinel
  key). For `keys`, the real values of the env file are also compared with the
  captured text, inside a throwaway container, so they never reach the script.
- Only `keys` uses real credentials, passed to Docker with `--env-file`. Its paid
  chat turns (keyed run B) run only with `--paid-turns N`. They come from
  `evaluation/m7/m5-live-set-v1.json` (the M5 8-turn live set), with a spend cap,
  a per-turn power and sleep guard, and a comparison with the native results.
- `--expect-platform linux/amd64` on `image`, `suite`, or `run` asserts the image
  platform Cloud Run needs.
