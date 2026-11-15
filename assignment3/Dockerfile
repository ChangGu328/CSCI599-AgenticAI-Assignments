# Adapted from https://tailscale.com/docs/install/cloud/cloudrun - the tailscaled and tailscale binaries are copied from the official image, as in the M1 spike.
# Assignment 3 instance image (ADR 0070 point 1). Build context: this directory alone.
#
# - Hermes Agent at tag v0.22.7, checked to be commit b200f5bc60e31588ba2cb60e288029c4a54ba5fa,
#   installed with `uv sync --frozen --extra messaging --no-dev` from its own lockfile.
# - Python 3.14.7 base, tailscale 1.104.7 and uv 0.12.18, each pinned by digest.
# - The custom skill installed from the public tap in a new, empty Hermes home at build time;
#   the transcript is printed into the build log and kept at /opt/a3/skill-install-transcript.txt.
# - Runs as the non-root user a3 (uid 10001). The entrypoint is the start supervisor.
#
# Build arguments (set by deploy/cloudbuild.yaml): SOURCE_COMMIT, SKILL_TAP (owner/repository of
# the public skill, read by deploy/deploy.sh from the M3 publication evidence).

FROM docker.io/tailscale/tailscale:v1.104.7@sha256:72c1e19e0aedca96b8533bbb0b4368564410ff20b17e53b804eb6c1f04a31be4 AS tailscale

FROM ghcr.io/astral-sh/uv:0.12.18@sha256:3adc3706091ce7c2fe595e669628caedd6d951551b92b258b7e7dbe06d9440bc AS uv

FROM docker.io/library/python:3.14.7-slim-trixie@sha256:51dafde81dbdb6ebde285137a295cf18a47ca95234fe388a343719cb97305b3d AS hermes_build
ARG HERMES_TAG=v0.22.7
ARG HERMES_COMMIT=b200f5bc60e31588ba2cb60e288029c4a54ba5fa
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends git ca-certificates build-essential \
    && rm -rf /var/lib/apt/lists/*
# Hermes reads its version from an install stamp when there is no .git (its own Docker
# build does the same with scripts/write_install_stamp.py), so `hermes --version` shows the
# tag and the commit instead of "unknown".
RUN git clone --depth 1 --branch "$HERMES_TAG" https://github.com/NousResearch/hermes-agent.git /opt/hermes \
    && test "$(git -C /opt/hermes rev-parse HEAD)" = "$HERMES_COMMIT" \
    && git -C /opt/hermes rev-parse HEAD > /opt/hermes/.a3-hermes-commit \
    && cd /opt/hermes \
    && python3 scripts/write_install_stamp.py --output /opt/hermes/install-stamp.json \
        --commit "$HERMES_COMMIT" --base-version "${HERMES_TAG#v}" --distance 0 \
        --source docker --distribution docker --update-mechanism external \
    && rm -rf /opt/hermes/.git
WORKDIR /opt/hermes
ENV UV_PYTHON=/usr/local/bin/python3.14 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1
RUN uv sync --frozen --extra messaging --no-dev \
    && /opt/hermes/.venv/bin/hermes --version

FROM docker.io/library/python:3.14.7-slim-trixie@sha256:51dafde81dbdb6ebde285137a295cf18a47ca95234fe388a343719cb97305b3d
ARG SOURCE_COMMIT=unknown
ARG SKILL_TAP=""
LABEL app="csci599-a3" \
      org.opencontainers.image.revision="${SOURCE_COMMIT}"
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends ca-certificates git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home --home-dir /var/lib/a3 --shell /usr/sbin/nologin a3
COPY --from=tailscale /usr/local/bin/tailscaled /usr/local/bin/tailscaled
COPY --from=tailscale /usr/local/bin/tailscale /usr/local/bin/tailscale
COPY --from=hermes_build /opt/hermes /opt/hermes

# The custom skill, from the public tap, in a new and empty Hermes home (T-ADV-03).
COPY deploy/install-skill.sh /opt/a3/install-skill.sh
RUN sh /opt/a3/install-skill.sh "$SKILL_TAP"

COPY src /app/src
COPY a3_assistant /app/a3_assistant
COPY a3_memory /app/a3_memory
COPY profile /app/profile
COPY skills /app/skills
COPY deploy/hermes /app/deploy/hermes
RUN /opt/hermes/.venv/bin/python -m compileall -q /app/src /app/a3_assistant /app/a3_memory \
    && PYTHONPATH=/app/src:/app /opt/hermes/.venv/bin/python -c "import a3_supervisor.supervisor, a3_router.server, a3_state.sync, a3_broker.server, a3_operator.server, a3_assistant, a3_memory" \
    && printf '%s\n' "$SOURCE_COMMIT" > /app/.a3-source-commit \
    && chmod -R a+rX /app /opt/a3

USER 10001:10001
WORKDIR /var/lib/a3
ENV HOME=/var/lib/a3 \
    HERMES_HOME=/var/lib/a3/hermes \
    A3_STATE_RUNTIME_DIR=/var/lib/a3/state \
    PYTHONPATH=/app/src:/app \
    PATH=/opt/hermes/.venv/bin:/usr/local/bin:/usr/bin:/bin \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080
EXPOSE 8080
ENTRYPOINT ["/opt/hermes/.venv/bin/python", "-m", "a3_supervisor"]
