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
# (linux/amd64 for Cloud Run, linux/arm64 for local checks), so the image verified
# in M7 is the image M8 deploys. The tag names the base; the digest fixes it.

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

# A fixed non-root user. The code stays owned by root, so the app cannot change
# it; only the vector index belongs to the app user, because Chroma 1.5.9 writes
# to chroma.sqlite3 even when it only reads. With the index writable, the
# read-only fallback (a temporary copy, which costs about 254 MiB of memory on
# Cloud Run) is not used (ADR 0036, ADR 0039).
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid 10001 --create-home --home-dir /home/app \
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

# exec makes uvicorn PID 1, so it receives Cloud Run's SIGTERM directly. Cloud
# Run sends SIGKILL 10 seconds after SIGTERM; open requests get 4 seconds, then
# uvicorn cancels them and runs the lifespan cleanup, and a cancelled stream's
# own cleanup is bounded at 5 seconds, so shutdown ends before the SIGKILL.
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port \"${PORT:-8080}\" --timeout-graceful-shutdown 4"]
