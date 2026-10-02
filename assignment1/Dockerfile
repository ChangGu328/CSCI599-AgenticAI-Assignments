# syntax=docker/dockerfile:1
# Multi-stage, non-root image for the Assignment 1 agent (ADR 0024).
# Base images are pinned by multi-architecture index digest, so the same file builds
# linux/arm64 locally and linux/amd64 for Cloud Run. Credentials are runtime-only.

ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.12.18@sha256:3adc3706091ce7c2fe595e669628caedd6d951551b92b258b7e7dbe06d9440bc
ARG PYTHON_IMAGE=python:3.13.15-slim@sha256:7c61056e61ac89e852de05f3dc6fa51a6dd2181797bceed46aa725dd7cb2cd3b
ARG NODE_IMAGE=node:24.21.0-slim@sha256:0e0ff40c39bc087845bfb27465a0df4ea419520094bc35842ff83dd8cbe6f9b6

FROM ${UV_IMAGE} AS uv

# Python dependencies from uv.lock only; development tools are excluded.
FROM ${PYTHON_IMAGE} AS python-deps
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev

# MCP servers from package-lock.json; npm runs no package scripts.
FROM ${NODE_IMAGE} AS node-deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --omit=dev --no-audit --no-fund \
    && npm cache clean --force

# tini as PID 1 forwards SIGTERM; Python as PID 1 ignores one that arrives before
# uvicorn installs its handlers. Only the static binary reaches the runtime.
FROM ${PYTHON_IMAGE} AS init
RUN apt-get update \
    && apt-get install --yes --no-install-recommends tini=0.19.0-* \
    && rm -rf /var/lib/apt/lists/*

# Runtime: the same Python slim base plus only the official node binary. Without npm
# or npx, startup cannot download packages; application files stay root-owned.
FROM ${PYTHON_IMAGE} AS runtime
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    A1_LOG_DESTINATION=stdout
RUN useradd --uid 10001 --user-group --create-home --shell /usr/sbin/nologin app
COPY --from=init /usr/bin/tini-static /usr/bin/tini
COPY --from=node-deps /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY --from=python-deps /app/.venv /app/.venv
COPY --from=node-deps /app/node_modules /app/node_modules
COPY .node-version .python-version main.py ./
COPY app ./app
COPY data ./data
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "main.py"]
