"""Redaction of traces before they are written (guardrail layer "Redaction", plan Section 6).

Every text value that reaches the trace passes through Redactor.redact first. It removes:

- every secret value the service registered at start-up (model keys, session and edge secrets,
  database passwords), wherever it appears in a text;
- text with the shape of a credential: Claude and Google API keys, bearer tokens, private key blocks,
  and password or token assignments;
- bank numbers: IBANs and runs of 8 to 17 digits that stand alone (not part of an identifier, a
  UUID or a timestamp) keep only their last four digits;
- the value of any mapping key that names a credential (password, secret, token, api_key,
  authorization) or a bank number (account_number, routing_number, iban).

The trace writer applies it to every event (servicekit.trace); a test with a sentinel value checks
it, and a removal test checks that the test fails without it (check T-SAFE-02).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from .settings import Secret

SECRET_MARK = "[redacted-secret]"
MIN_REGISTERED_LENGTH = 8

_CREDENTIAL_SHAPES = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{8,}=*"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
    re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*[^\s,;]+"),
)
_IBAN = re.compile(r"\b[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}\b")
_DIGIT_RUN = re.compile(r"(?<![0-9A-Za-z_-])[0-9]{8,17}(?![0-9A-Za-z_-])")

_SECRET_KEYS = frozenset({"password", "passwd", "secret", "token", "api_key", "apikey", "authorization"})
_BANK_KEYS = frozenset({"account_number", "routing_number", "iban", "bank_account"})


def mask_bank_number(text: str) -> str:
    """All but the last four characters replaced by asterisks."""
    if len(text) <= 4:
        return "*" * len(text)
    return "*" * (len(text) - 4) + text[-4:]


def _key_kind(key: str) -> str | None:
    lowered = key.lower().replace("-", "_")
    if lowered in _BANK_KEYS or lowered.endswith(("_account_number", "_routing_number")):
        return "bank"
    if lowered in _SECRET_KEYS or lowered.endswith(("_password", "_secret", "_token", "_api_key")):
        return "secret"
    return None


class Redactor:
    """Removes registered secrets, credential shapes and bank numbers from text and nested values."""

    def __init__(self, secrets: Iterable[Secret] = ()) -> None:
        self._values: list[str] = []
        for secret in secrets:
            self.register(secret)

    def register(self, secret: Secret) -> None:
        value = secret.reveal()
        if len(value) >= MIN_REGISTERED_LENGTH and value not in self._values:
            self._values.append(value)
            self._values.sort(key=len, reverse=True)

    def redact_text(self, text: str) -> str:
        for value in self._values:
            text = text.replace(value, SECRET_MARK)
        for shape in _CREDENTIAL_SHAPES:
            text = shape.sub(SECRET_MARK, text)
        text = _IBAN.sub(lambda match: mask_bank_number(match.group(0)), text)
        return _DIGIT_RUN.sub(lambda match: mask_bank_number(match.group(0)), text)

    def redact(self, value: Any) -> Any:
        """The value with every string redacted; mappings, lists and tuples are rebuilt, the rest returned as is."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, Mapping):
            rebuilt: dict[Any, Any] = {}
            for key, item in value.items():
                kind = _key_kind(key) if isinstance(key, str) else None
                if kind == "secret" and item is not None:
                    rebuilt[key] = SECRET_MARK
                elif kind == "bank" and isinstance(item, str | int):
                    rebuilt[key] = mask_bank_number(str(item))
                else:
                    rebuilt[key] = self.redact(item)
            return rebuilt
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact(item) for item in value)
        return value
