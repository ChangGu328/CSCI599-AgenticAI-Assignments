# Assignment 2 container image: the FastAPI app, the LangGraph orchestration, the
# baked PEP index (D4), and the static chat page, for Google Cloud Run.
#
# Shape from handout Section 4.2: a multi-stage python:3.13-slim build, a non-root
# user, and uvicorn serving main:app on 0.0.0.0 at Cloud Run's injected PORT.
# .dockerignore is an allowlist, so .env, tests, planning records, and local
# environments never reach the build context. Build and checks:
# docs/sections/deployment.md. Decisions: ADR 0051.
#
# Both stages use the same base, pinned by the digest of its multi-platform index
# (linux/amd64 for Cloud Run, linux/arm64 for local checks). The pin fixes the
# base only: each platform's build installs its own wheels, and M8's Cloud Build
# image is another build, so every image is verified for itself (ADR 0055).
# The tag names the base; the digest fixes it.

FROM python:3.13-slim@sha256:b3575dcf816cdacc5292df77a6e3e59b8941631078373a045efa2ac1e9c5c3b2 AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore

# Dependencies come only from requirements.txt, the hashed export of uv.lock:
# --require-hashes rejects any file whose hash is not pinned, and --only-binary
# rejects source builds, so no compiler is needed or shipped. `pip check` fails
# the build if the installed set is inconsistent.
RUN python -m venv /opt/venv
COPY requirements.txt /tmp/requirements.txt
RUN /opt/venv/bin/pip install --require-hashes --only-binary=:all: -r /tmp/requirements.txt \
 && /opt/venv/bin/pip check


FROM python:3.13-slim@sha256:b3575dcf816cdacc5292df77a6e3e59b8941631078373a045efa2ac1e9c5c3b2 AS runtime

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# tini runs as PID 1 and passes signals on. The kernel drops a signal sent to a
# PID 1 that has no handler for it, and uvicorn installs its SIGTERM handler only
# after importing the app (about 2 s), so without tini a stop during startup is
# lost until SIGKILL. -e 143 reports uvicorn's re-raised SIGTERM after a graceful
# shutdown as a clean exit (ADR 0055, K1). The version is pinned: if Debian drops
# it, the build fails loudly instead of changing the image silently.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tini=0.19.0-3+b8 \
 && rm -rf /var/lib/apt/lists/*

# A fixed non-root user. The code stays owned by root, so the app cannot change
# it; only the vector index belongs to the app user, because Chroma 1.5.9 opens
# every index file for writing even when it only reads. Owning the index lets the
# app open it in place, with no startup copy and no dependence on a writable /tmp
# (ADR 0036, ADR 0039). It does not save memory on Cloud Run: opening the files
# for writing copies them into the in-memory writable layer, about 254 MiB
# (ADR 0054 section 6).
RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid 10001 --create-home --home-dir /home/app \
      --shell /usr/sbin/nologin app

WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY main.py ./
COPY src ./src
COPY static ./static
# The tracked chunk plan, so `python -m src.rag.verify_index` can check the baked
# index inside the image; the metadata database is opened read-only by the app.
COPY data/corpus/manifest-v2.json ./data/corpus/manifest-v2.json
COPY data/generated/index_manifest.json data/generated/peps.sqlite ./data/generated/
COPY --chown=10001:10001 chroma_index ./chroma_index
RUN python -m compileall -q main.py src

USER 10001:10001
EXPOSE 8080

# tini passes Cloud Run's SIGTERM to uvicorn (exec replaces the shell). Before
# uvicorn's handler exists the signal ends the process at once; after it, open
# requests get 4 seconds, then uvicorn cancels them and runs the lifespan cleanup,
# and a cancelled stream's own cleanup is bounded at 5 seconds, so shutdown ends
# before Cloud Run's SIGKILL 10 seconds after SIGTERM.
ENTRYPOINT ["/usr/bin/tini", "-e", "143", "--"]
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port \"${PORT:-8080}\" --timeout-graceful-shutdown 4"]
