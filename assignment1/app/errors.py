"""Trusted errors suitable for the public HTTP boundary."""


class ServiceError(Exception):
    """Expose only deliberate, sanitized messages; never wrap raw provider text."""

    def __init__(self, code: str, status_code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.message = message
