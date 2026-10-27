"""HTTP layer: the FastAPI app, SSE framing, request schemas, and health (M5)."""

from src.api.app import create_app

__all__ = ["create_app"]
