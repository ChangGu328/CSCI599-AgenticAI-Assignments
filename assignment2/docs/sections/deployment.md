# Deployment

This section covers the container image (M7). The Cloud Run deployment
(`deploy.sh`, M8) is added when M8 delivers it. Design decisions: ADR 0051.
Status: provisional (ADR 0050). The image builds and passes its contents, secret,
in-image test, and run checks on the code before the M6 merge
(`planning/evidence/m7-provisional-checks-20261027.json`). Started with real
credentials (passed to `docker run --env-file` only), it reports every component
`ok` (`planning/evidence/m7-run-keys-a-v1-20261027.json`). Chat turns with real
providers in the container and the post-M6 gate have not run. Nothing is deployed.

## The image

`Dockerfile` follows handout Section 4.2:

| Property | Value |
| --- | --- |
| Stages | `build` (installs dependencies into `/opt/venv`) and `runtime` |
| Base | `python:3.13-slim`, pinned by the digest of its multi-platform index (linux/amd64 and linux/arm64) |
| Dependencies | `requirements.txt` only (the hashed export of `uv.lock`), installed with `--require-hashes --only-binary=:all:`, then `pip check` |
| User | `app`, uid and gid 10001 (non-root) |
| Command | `exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8080}" --timeout-graceful-shutdown 4` |
| Port | Cloud Run's `PORT` (8080 when unset); `EXPOSE 8080` |

What the image contains under `/app`:

- `main.py`, `src/`, and `static/` (owned by root, so the app cannot change its
  own code or page);
- `chroma_index/`, the baked vector index (D4), owned by the runtime user,
  because Chroma writes to `chroma.sqlite3` even when it only reads;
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
  the Dockerfile copies, then excludes caches, env files, `node_modules`, key
  files, and SQLite sidecar files again.
- `.gcloudignore` is an allowlist for `gcloud builds submit`. Without it, gcloud
  would follow `.gitignore` and leave out `chroma_index/` and `data/generated/`,
  and the image built in Cloud Build would have no index. Check the upload list
  locally (no cloud call) with:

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
`exec uvicorn ... --port ${PORT:-8080}` command shape as this image. Results:

- Every SSE frame arrived as it was produced, over HTTP/2 and HTTP/1.1, for GET and
  for POST with a JSON body. Arrival gaps matched the server's intervals with a
  constant delay.
- A stream that was silent for 25 seconds, with a keep-alive comment every 10
  seconds, stayed open.
- `Cache-Control: no-cache, no-store, no-transform` and `X-Accel-Buffering: no`
  reached the client unchanged.

So the app needs no extra configuration against response buffering. M8 repeats the
check with the real app (T-UI-06 live).

## Shutdown on Cloud Run

Cloud Run sends SIGTERM, then SIGKILL 10 seconds later. uvicorn runs as PID 1 and
gives open requests 4 seconds, then cancels them and runs the app's lifespan
cleanup. A cancelled chat stream's own cleanup is bounded at 5 seconds, so
shutdown ends before the SIGKILL.

## Size, memory, and start time (local, provisional)

Measured on this Mac with the native linux/arm64 image under `--memory 1g --cpus 1`
(ADR 0054). Cloud Run runs linux/amd64 and is measured again in M8.

| Measure | Value |
| --- | --- |
| Image, compressed layers (what a registry stores) | about 542 MB (516 MiB); linux/amd64 about 550 MB |
| Files in `/app` | 298 MB, of which the index is 267 MB; `/opt/venv` 1.1 GB uncompressed |
| Cold start to the first `/health` 200 (from `docker run`) | 0.9 to 2.0 s; warm-up done by 3.2 s |
| Idle memory, index loaded in place | 222 to 232 MiB |
| Idle memory, read-only index copied to a tmpfs `/tmp` | 470 MiB |
| Peak during a turn with no reachable provider (not a real turn) | 230 to 268 MiB |

Chroma opens every index file for writing, so the first open copies the whole
index (about 254 MiB) into the container's writable layer. On Cloud Run that layer
is in memory, so expect about 490 MiB at idle there. Memory during a real turn
with real providers has not been measured yet.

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

Scenarios for `run`: `no-keys`, `read-only` (read-only root filesystem with a
tmpfs `/tmp`), `read-only-no-tmp`, `tavily-unreachable`, `no-network`,
`stream-at-sigterm`, and `keys`. Each one runs with `--memory 1g --cpus 1`. Only
`keys` uses real credentials, passed to Docker with `--env-file`. It makes paid
chat turns only with `--paid-turns N`.
