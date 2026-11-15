"""Read-only Google Cloud calls of the supervisor: metadata token, secrets, one object.

The access token comes from the metadata server of the instance and is cached in memory
until shortly before it expires. Secrets are read with the Secret Manager REST API; the
restart switch object is read with the Cloud Storage JSON API. The one write is
``create_object``: a create-only heartbeat object under the evidence prefix of the bucket
(ADR 0074); the state prefix keeps its single writer, the state sync daemon (ADR 0050).
Every call has a timeout and returns an outcome instead of raising.
"""

from __future__ import annotations

import base64
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

TOKEN_PATH = "/computeMetadata/v1/instance/service-accounts/default/token"
PROJECT_PATH = "/computeMetadata/v1/project/project-id"
TOKEN_MARGIN_SECONDS = 120.0
MAX_SECRET_BYTES = 256 * 1024
MAX_OBJECT_BYTES = 64 * 1024

Opener = Callable[[urllib.request.Request, float], tuple[int, bytes]]


def urllib_opener(request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
    """One HTTP exchange. Returns (status, body); status 0 means no answer."""
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return int(response.status), response.read(MAX_SECRET_BYTES + 1)
    except urllib.error.HTTPError as error:
        try:
            body = error.read(4096)
        except OSError:
            body = b""
        return int(error.code), body
    except (OSError, ValueError):
        return 0, b""


@dataclass(frozen=True)
class SecretValue:
    """The outcome of one secret read. ``value`` is None unless ``status`` is ``ok``."""

    status: str
    value: str | None = None
    version: str = ""
    create_time: str = ""

    def __repr__(self) -> str:
        shown = "<set>" if self.value is not None else "None"
        return f"SecretValue(status={self.status!r}, value={shown}, version={self.version!r})"


class Gcp:
    def __init__(
        self,
        *,
        metadata_endpoint: str,
        secret_endpoint: str,
        gcs_endpoint: str,
        project: str,
        timeout: float,
        opener: Opener = urllib_opener,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._metadata = metadata_endpoint.rstrip("/")
        self._secrets = secret_endpoint.rstrip("/")
        self._gcs = gcs_endpoint.rstrip("/")
        self._project = project
        self._timeout = timeout
        self._open = opener
        self._clock = clock
        self._lock = threading.Lock()
        self._token = ""
        self._token_until = 0.0

    def __repr__(self) -> str:
        return f"Gcp(project={self._project!r})"

    # --- metadata ---

    def _metadata_get(self, path: str) -> tuple[int, bytes]:
        request = urllib.request.Request(
            self._metadata + path, headers={"Metadata-Flavor": "Google"}
        )
        return self._open(request, self._timeout)

    def token(self) -> str | None:
        with self._lock:
            if self._token and self._clock() < self._token_until:
                return self._token
        status, body = self._metadata_get(TOKEN_PATH)
        if status != 200:
            return None
        try:
            data = json.loads(body)
            token = str(data["access_token"])
            lifetime = float(data.get("expires_in", 300))
        except (ValueError, KeyError, TypeError):
            return None
        with self._lock:
            self._token = token
            self._token_until = self._clock() + max(lifetime - TOKEN_MARGIN_SECONDS, 30.0)
        return token

    def project(self) -> str:
        """The configured project, else the instance's project from the metadata server."""
        if self._project:
            return self._project
        status, body = self._metadata_get(PROJECT_PATH)
        if status == 200:
            text = body.decode("ascii", errors="replace").strip()
            if text and all(ch.isalnum() or ch in "-_.:" for ch in text):
                self._project = text
        return self._project

    # --- Secret Manager ---

    def secret(self, name: str, *, with_time: bool = False) -> SecretValue:
        token = self.token()
        if token is None:
            return SecretValue("no_token")
        project = self.project()
        if not project:
            return SecretValue("no_project")
        base = f"{self._secrets}/v1/projects/{project}/secrets/{urllib.parse.quote(name)}"
        request = urllib.request.Request(
            base + "/versions/latest:access", headers={"Authorization": "Bearer " + token}
        )
        status, body = self._open(request, self._timeout)
        if status == 404:
            return SecretValue("missing")
        if status in (400, 403):
            return SecretValue("not_readable")
        if status != 200:
            return SecretValue("unavailable")
        try:
            data = json.loads(body)
            raw = base64.b64decode(data["payload"]["data"], validate=True)
            version = str(data.get("name", "")).rsplit("/", 1)[-1]
        except (ValueError, KeyError, TypeError):
            return SecretValue("unreadable")
        if len(raw) > MAX_SECRET_BYTES:
            return SecretValue("too_large")
        try:
            value = raw.decode("utf-8")
        except UnicodeDecodeError:
            return SecretValue("unreadable")
        if not value.strip():
            return SecretValue("empty", version=version)
        created = ""
        if with_time and version:
            meta = urllib.request.Request(
                f"{base}/versions/{urllib.parse.quote(version)}",
                headers={"Authorization": "Bearer " + token},
            )
            meta_status, meta_body = self._open(meta, self._timeout)
            if meta_status == 200:
                try:
                    created = str(json.loads(meta_body).get("createTime", ""))
                except ValueError:
                    created = ""
        return SecretValue("ok", value, version, created)

    # --- Cloud Storage (read only) ---

    def create_object(self, bucket: str, name: str, data: bytes) -> str:
        """Create one object that must not exist yet (``ifGenerationMatch=0``).

        Returns ``ok``, ``exists``, ``no_bucket``, ``no_token`` or ``unavailable``.
        """
        if not bucket:
            return "no_bucket"
        token = self.token()
        if token is None:
            return "no_token"
        url = (
            f"{self._gcs}/upload/storage/v1/b/{urllib.parse.quote(bucket, safe='')}/o"
            f"?uploadType=media&ifGenerationMatch=0&name={urllib.parse.quote(name, safe='')}"
        )
        request = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        status, _ = self._open(request, self._timeout)
        if status == 200:
            return "ok"
        if status == 412:
            return "exists"
        return "unavailable"

    def read_object(self, bucket: str, name: str) -> tuple[str, bytes]:
        """``("ok", body)``, ``("missing", b"")`` or ``(<reason>, b"")``."""
        if not bucket:
            return "no_bucket", b""
        token = self.token()
        if token is None:
            return "no_token", b""
        url = (
            f"{self._gcs}/storage/v1/b/{urllib.parse.quote(bucket, safe='')}/o/"
            f"{urllib.parse.quote(name, safe='')}?alt=media"
        )
        request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
        status, body = self._open(request, self._timeout)
        if status == 404:
            return "missing", b""
        if status != 200:
            return "unavailable", b""
        if len(body) > MAX_OBJECT_BYTES:
            return "too_large", b""
        return "ok", body
