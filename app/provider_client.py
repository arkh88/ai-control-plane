"""Shared HTTP client dependency for model provider requests."""

import httpx
from fastapi import HTTPException, Request


def get_provider_client(request: Request) -> httpx.AsyncClient:
    """Return the shared provider client created at application startup."""

    client = getattr(request.app.state, "provider_client", None)

    if client is None:
        raise HTTPException(
            status_code=503,
            detail="Model provider unavailable.",
        )

    return client
