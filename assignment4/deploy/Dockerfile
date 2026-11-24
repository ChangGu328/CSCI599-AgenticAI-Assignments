# One image definition for every Countersign container, chosen by the build argument SERVICE:
# desk and gate (the services), migrate (the one-off migration job) and tick (the Compose stand-in
# for Cloud Scheduler).
#
# The build context is never the assignment directory. deploy/build_context.py stages one directory
# per image under build/deploy-images/ that holds exactly: this file, launch.sh, requirements.txt
# (written by `uv export` from uv.lock: the runtime dependencies only, every package pinned with its
# hashes), src/servicekit and src/<SERVICE>. For migrate and tick, src/<SERVICE> is generated from
# deploy/migrate.py or deploy/tick.py. No local file such as .env can enter an image.
#
# The base image is pinned by the digest of its multi-platform index, the one the M1 cloud spike
# image used (read on 2026-11-20 with `docker buildx imagetools inspect python:3.13-slim`: Python
# 3.13.18 on Debian trixie, built 2026-11-05). The tag stays for the reader; the digest decides.
FROM python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90

ARG SERVICE
RUN case "${SERVICE}" in \
      desk|gate|migrate|tick) ;; \
      *) echo "the build argument SERVICE must be desk, gate, migrate or tick" >&2; exit 1 ;; \
    esac

# HOME points at /tmp, the one tmpfs of a read-only container, so that no library writes elsewhere.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src \
    HOME=/tmp \
    PORT=8080 \
    A4_SERVICE=${SERVICE}

WORKDIR /app
COPY requirements.txt ./requirements.txt
# Wheels only, every hash checked, no dependency resolution: requirements.txt is the whole set.
RUN pip install --require-hashes --no-deps --only-binary=:all: -r requirements.txt

COPY launch.sh /usr/local/bin/a4-launch
RUN chmod 0555 /usr/local/bin/a4-launch
COPY src/servicekit ./src/servicekit
COPY src/${SERVICE} ./src/${SERVICE}

# The build identifier comes last, so that a new identifier does not repeat the package install.
ARG BUILD_ID=unknown
ENV A4_BUILD_ID=${BUILD_ID}

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin countersign
USER 10001
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/a4-launch"]
