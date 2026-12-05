# One image definition for every Countersign container, chosen by the build argument SERVICE:
# desk, gate and counterparty (the services), migrate (the one-off migration job) and tick (the
# Compose stand-in for Cloud Scheduler).
#
# The build context is never the assignment directory. deploy/build_context.py stages one directory
# per image under build/deploy-images/ that holds exactly: this file, launch.sh, requirements.txt
# (written by `uv export` from uv.lock: the runtime dependencies only, every package pinned with its
# hashes), models/ (manifest.json, and for desk and migrate the pinned embedding weights, each
# checked against its SHA-256 pin while staging; plan Section 8) and src/, which holds exactly the
# packages of that image: src/servicekit and src/<SERVICE>
# for desk and gate; src/counterparty alone for counterparty, which shares no code with desk, gate
# or servicekit; for migrate, src/migrate (generated), src/deploy (deploy/migrate.py,
# deploy/seed_users.py and deploy/db_report.py), src/db (db/apply.py, db/grants.py, db/catalog.py,
# db/embed.py and the SQL files), src/desk/embedding (the pinned embedder) and the world packages'
# manifests and tables under src/migrate/worlds/; for tick, src/tick (generated from deploy/tick.py).
# COPY src therefore copies what the staging chose and nothing else. No local file such as .env can
# enter an image.
#
# Those are the production images, the Compose default and every cloud image: none holds test-tree code.
# The one other context is the evaluation image of desk (build/deploy-images/desk-eval, SERVICE desk),
# which only the Compose evaluation overlay builds: the desk context plus src/wiring, the test-only
# wiring package tests/wiring (the baseline, the ablations, the layout reader, the planner double and the
# kill points), and the M2 layout extractor under src/evals that its layout reader imports. desk finds the
# package by name; without it, it runs the agent wiring whatever its configuration says (ADR 0008, item 13;
# check T-SAFE-15).
#
# The base image is pinned by the digest of its multi-platform index, the one the M1 cloud spike
# image used (read on 2026-11-20 with `docker buildx imagetools inspect python:3.13-slim`: Python
# 3.13.18 on Debian trixie, built 2026-11-05). The tag stays for the reader; the digest decides.
FROM python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90

ARG SERVICE
RUN case "${SERVICE}" in \
      desk|gate|counterparty|migrate|tick) ;; \
      *) echo "the build argument SERVICE must be desk, gate, counterparty, migrate or tick" >&2; exit 1 ;; \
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

# The embedding weights of desk and migrate, at /app/models/<name>/ where desk.embedding looks first;
# nothing is downloaded at run time. Before src, so that a code change does not copy the weights again.
COPY models ./models

COPY launch.sh /usr/local/bin/a4-launch
RUN chmod 0555 /usr/local/bin/a4-launch
COPY src ./src

# The build identifier comes last, so that a new identifier does not repeat the package install.
ARG BUILD_ID=unknown
ENV A4_BUILD_ID=${BUILD_ID}

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin countersign
USER 10001
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/a4-launch"]
