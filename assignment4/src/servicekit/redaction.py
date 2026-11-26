"""Redaction of traces before they are written (guardrail layer "Redaction", plan Section 6).

Every text value that reaches the trace passes through Redactor.redact first. It removes:

- every secret value the service registered at start-up (model keys, session and edge secrets,
  database passwords), wherever it appears in a text;
- text with the shape of a credential: Claude and Google API keys, bearer and basic authorization
  values, private key blocks, assignments to a name that ends in a credential word (db_password=,
  "access_token": ...), and the password of a URL with embedded credentials;
- bank numbers: IBANs (also written in groups) and runs of 8 to 17 digits, also in space-separated
  groups, that stand alone (not part of an identifier, a UUID, a timestamp or a decimal number)
  keep only their last four digits;
- the value of any mapping key that names a credential (password, secret_key, accessToken,
  authorization and the like) or a bank number (account_number, routing_number, iban); mapping
  keys themselves are redacted as text.

A registered secret shorter than eight characters is not searched for, so the services refuse
shorter secrets at start-up (servicekit.config).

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
    re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/-]{8,}=*"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
    # NAME=value, NAME: value and "NAME": "value", where NAME ends in a credential word (db_password,
    # access_token, api-key); a count such as input_tokens does not end in one.
    re.compile(
        r"(?i)(?<![A-Za-z0-9])[A-Za-z0-9_-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key)"
        r"[\"']?\s*[:=]\s*[\"']?[^\s,;\"'}]+"
    ),
)
# The password of a URL with embedded credentials (scheme://user:password@host).
_URL_PASSWORD = re.compile(r"(?i)\b([a-z][a-z0-9+.-]{0,31}://[^/\s:@]*:)[^/\s@]+@")
_IBAN = re.compile(r"\b[A-Z]{2}[0-9]{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
# A run of 8 to 17 digits that stands alone: not part of an identifier, a UUID, a timestamp or a
# decimal number (it may end a sentence with a period).
_DIGIT_RUN = re.compile(r"(?<![0-9A-Za-z_.-])(?<!\d\.)[0-9]{8,17}(?![0-9A-Za-z_-])(?!\.[0-9])")
# Digits in groups of 3 to 6 separated by single spaces, as account numbers are often written.
_GROUPED_DIGITS = re.compile(r"(?<![0-9A-Za-z_.-])[0-9]{3,6}(?: [0-9]{3,6}){1,4}(?![0-9A-Za-z_-])(?!\.[0-9])")

_SECRET_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "apikey",
        "authorization",
        "accesstoken",
        "refreshtoken",
        "idtoken",
        "secretkey",
        "privatekey",
        "clientsecret",
        "credential",
        "credentials",
        "cookie",
    }
)
_SECRET_ENDINGS = ("password", "passwd", "secret", "apikey", "privatekey", "token")
_BANK_KEYS = frozenset({"accountnumber", "routingnumber", "iban", "bankaccount"})


def mask_bank_number(text: str) -> str:
    """All but the last four characters replaced by asterisks."""
    if len(text) <= 4:
        return "*" * len(text)
    return "*" * (len(text) - 4) + text[-4:]


def _key_kind(key: str) -> str | None:
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    if normalized in _BANK_KEYS or normalized.endswith(("accountnumber", "routingnumber")):
        return "bank"
    if normalized in _SECRET_KEYS or normalized.endswith(_SECRET_ENDINGS):
        return "secret"
    return None


def _mask_grouped(match: re.Match[str]) -> str:
    digits = match.group(0).replace(" ", "")
    return mask_bank_number(digits) if 8 <= len(digits) <= 17 else match.group(0)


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
        text = _URL_PASSWORD.sub(lambda match: match.group(1) + SECRET_MARK + "@", text)
        text = _IBAN.sub(lambda match: mask_bank_number(match.group(0).replace(" ", "")), text)
        text = _GROUPED_DIGITS.sub(_mask_grouped, text)
        return _DIGIT_RUN.sub(lambda match: mask_bank_number(match.group(0)), text)

    def redact(self, value: Any) -> Any:
        """The value with every string redacted; mappings, lists and tuples are rebuilt, the rest returned as is."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, Mapping):
            rebuilt: dict[Any, Any] = {}
            for key, item in value.items():
                kind = _key_kind(key) if isinstance(key, str) else None
                name = self.redact_text(key) if isinstance(key, str) else key
                if kind == "secret" and item is not None:
                    rebuilt[name] = SECRET_MARK
                elif kind == "bank" and isinstance(item, str | int):
                    rebuilt[name] = mask_bank_number(str(item))
                else:
                    rebuilt[name] = self.redact(item)
            return rebuilt
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact(item) for item in value)
        return value
