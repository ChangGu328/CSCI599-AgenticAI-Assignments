"""Assignment 2 entry point: `uvicorn main:app` (handout Section 4.2).

`app` serves the chat page at `/`, streams answers from `POST /api/chat` as
Server-Sent Events, and reports per-dependency status at `/health`. Creating it
makes no network call and never fails because a dependency is missing.

Local run, from this directory:

    uv run --frozen uvicorn main:app --host 127.0.0.1 --port 8080

`python main.py` does the same and reads `PORT` (Cloud Run sets it) and `HOST`.
"""

from __future__ import annotations

import os

from src.api.app import create_app

app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8080"))
    )
