# Adapted from https://tailscale.com/docs/install/cloud/cloudrun and https://github.com/NousResearch/hermes-agent/blob/v0.22.7/Dockerfile - the tailscaled and tailscale binaries are copied from the official image, and the fixed SQLite stage follows the Hermes image (same version, checksum and options).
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

# SQLite 3.53.4 built from source: Debian trixie ships 3.46.1, which has the upstream WAL-reset
# corruption bug (https://sqlite.org/wal.html#walresetbug); Hermes warns about it at run time and
# its own image builds this library (ADR 0073). Built on the same base as the runtime, so the
# library matches its libc. The tarball is checked against its SHA-256 before it is unpacked.
FROM docker.io/library/python:3.14.7-slim-trixie@sha256:51dafde81dbdb6ebde285137a295cf18a47ca95234fe388a343719cb97305b3d AS sqlite_build
ARG SQLITE_AUTOCONF_VERSION=3530400
ARG SQLITE_SHA256=0e9483900e92cd5de8fd48d16bf9200145a61f7fd5be542a5ac81d8a9516eb9c
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends build-essential ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && (curl -fsSL --retry 1 --retry-all-errors --connect-timeout 15 --max-time 60 -o /tmp/sqlite.tar.gz \
          "https://sqlite.org/2026/sqlite-autoconf-${SQLITE_AUTOCONF_VERSION}.tar.gz" \
        || curl -fsSL --retry 3 --retry-all-errors --connect-timeout 15 --max-time 120 -o /tmp/sqlite.tar.gz \
          "https://sources.buildroot.net/sqlite/sqlite-autoconf-${SQLITE_AUTOCONF_VERSION}.tar.gz") \
    && printf '%s  %s\n' "${SQLITE_SHA256}" /tmp/sqlite.tar.gz > /tmp/sqlite.sha256 \
    && sha256sum -c /tmp/sqlite.sha256 \
    && tar -xzf /tmp/sqlite.tar.gz -C /tmp \
    && cd "/tmp/sqlite-autoconf-${SQLITE_AUTOCONF_VERSION}" \
    && CFLAGS="-O2 -DSQLITE_ENABLE_FTS3 -DSQLITE_ENABLE_FTS3_PARENTHESIS -DSQLITE_ENABLE_FTS4 \
        -DSQLITE_ENABLE_FTS5 -DSQLITE_ENABLE_RTREE -DSQLITE_ENABLE_GEOPOLY \
        -DSQLITE_ENABLE_COLUMN_METADATA -DSQLITE_ENABLE_UNLOCK_NOTIFY -DSQLITE_ENABLE_DBSTAT_VTAB \
        -DSQLITE_ENABLE_DBPAGE_VTAB -DSQLITE_ENABLE_MATH_FUNCTIONS -DSQLITE_ENABLE_PREUPDATE_HOOK \
        -DSQLITE_ENABLE_SESSION -DSQLITE_SECURE_DELETE -DSQLITE_THREADSAFE=1 \
        -DSQLITE_MAX_VARIABLE_NUMBER=250000" \
       ./configure --prefix=/opt/sqlite-fixed --disable-static \
    && make -j"$(nproc)" \
    && make install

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
COPY --from=sqlite_build /opt/sqlite-fixed/lib/libsqlite3.so.3.53.4 /usr/local/lib/
RUN ln -sf libsqlite3.so.3.53.4 /usr/local/lib/libsqlite3.so.0 \
    && ln -sf libsqlite3.so.3.53.4 /usr/local/lib/libsqlite3.so \
    && printf '/usr/local/lib\n' > /etc/ld.so.conf.d/000-sqlite-fixed.conf \
    && ldconfig \
    && python3 -c "import sqlite3, sys; v = sqlite3.sqlite_version_info; print('sqlite', sqlite3.sqlite_version); sys.exit('linked SQLite still has the WAL-reset bug') if v < (3, 51, 3) else None"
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
