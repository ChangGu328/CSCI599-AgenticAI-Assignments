# Image of the M1 cloud spikes A-4, A-1 and A-8: the desk-like and gate-like services and the
# two Cloud Run jobs. deploy.py stages the build context: this file, the cloudspike package and
# requirements.txt, which `uv export` writes from the settled uv.lock (spike group, every package
# pinned with its hashes). pip installs wheels only and checks every hash.
# The base image is pinned by the digest of its multi-platform index, read on 2026-11-20 with
# `docker buildx imagetools inspect python:3.13-slim`: Python 3.13.18 on Debian trixie, built
# 2026-11-05. The tag stays for the reader; the digest decides what is pulled.
FROM python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --require-hashes --no-deps --only-binary=:all: -r requirements.txt
COPY cloudspike ./cloudspike
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin spike
USER 10001

# The services; the jobs override the command (see cloudspike/commands.py).
CMD ["python", "-m", "cloudspike.service"]
