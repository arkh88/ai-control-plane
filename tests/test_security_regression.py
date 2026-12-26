"""Security regression tests for gateway access controls."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import require_application
from app.main import app
from app.provider_client import get_provider_client

client = TestClient(app)


def auth_headers(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def payload(model: str = "local-small") -> dict:
    return {
        "model": model,
        "messages": [{"role": "user", "content": "Security test"}],
        "stream": False,
    }


@pytest.fixture
def demo_key(credentials) -> str:
    """A database-format API key for demo-app."""

    return credentials.issue("demo-app")


@pytest.fixture
def security_lab(monkeypatch):
    """Use real authentication and a recording mock provider."""

    # The global conftest fixture normally skips authentication
    # for other API tests. Remove that override for this test.
    monkeypatch.delitem(
        app.dependency_overrides,
        require_application,
        raising=False,
    )

    provider_calls = []

    def handler(request):
        provider_calls.append(request)

        forwarded = json.loads(request.content)

        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-security-test",
                "object": "chat.completion",
                "created": 1700000000,
                "model": forwarded["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "Security test response",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": None,
            },
        )

    async def override_provider_client():
        transport = httpx.MockTransport(handler)

        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://mock-provider:8001",
            timeout=5.0,
            trust_env=False,
        ) as provider:
            yield provider

    monkeypatch.setitem(
        app.dependency_overrides,
        get_provider_client,
        override_provider_client,
    )

    return provider_calls


# 1. Positive control: authentication and routing succeed.
def test_valid_key_forwards_once(security_lab, demo_key):
    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=auth_headers(demo_key),
    )

    assert response.status_code == 200
    assert len(security_lab) == 1


# 2. Missing credentials must not reach inference.
def test_missing_key_never_reaches_provider(security_lab):
    response = client.post(
        "/v1/chat/completions",
        json=payload(),
    )

    assert response.status_code == 401
    assert security_lab == []


# 3. Invalid credentials must not reach inference.
def test_wrong_key_never_reaches_provider(security_lab):
    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=auth_headers("invalid-key"),
    )

    assert response.status_code == 401
    assert security_lab == []


# 4. Unsupported authentication schemes are rejected.
def test_basic_auth_cannot_bypass_bearer(security_lab, demo_key):
    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers={"Authorization": f"Basic {demo_key}"},
    )

    assert response.status_code == 401
    assert security_lab == []


# 5. A credential lookup failure must fail closed.
def test_credential_lookup_failure_fails_closed(security_lab, demo_key, credentials):
    credentials.fail = True

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=auth_headers(demo_key),
    )

    assert response.status_code == 503
    assert security_lab == []


# 6. A revoked key stops working on the next request.
def test_revoked_key_rejected(security_lab, demo_key, credentials):
    credentials.revoke(demo_key)

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=auth_headers(demo_key),
    )

    assert response.status_code == 401
    assert security_lab == []


# 7. A valid key for an application with no model permissions is denied.
def test_unknown_application_denied(security_lab, credentials):
    unregistered_key = credentials.issue("unregistered-app")

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=auth_headers(unregistered_key),
    )

    assert response.status_code == 403
    assert security_lab == []


# 8. A caller cannot impersonate another application.
def test_spoofed_identity_cannot_access_restricted_model(
    security_lab,
    demo_key,
):
    response = client.post(
        "/v1/chat/completions",
        json=payload("restricted-small"),
        headers={
            **auth_headers(demo_key),
            "X-Application-ID": "finance-assistant",
        },
    )

    assert response.status_code == 403
    assert security_lab == []
