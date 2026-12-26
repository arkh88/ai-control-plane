"""Tests for database-backed application API-key authentication."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from app.auth import require_application
from app.credentials import (
    StoredCredential,
    generate_api_key,
    parse_credential_id,
)
from app.main import app
from app.provider_client import get_provider_client

client = TestClient(app)


def payload(model: str = "local-small"):
    return {
        "model": model,
        "messages": [{"role": "user", "content": "Hello"}],
        "stream": False,
    }


def chat(api_key: str | None, model: str = "local-small"):
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    return client.post("/v1/chat/completions", json=payload(model), headers=headers)


@pytest.fixture
def real_auth(use_mock_provider, credentials, monkeypatch):
    """Enable real authentication against the in-memory credential store."""

    monkeypatch.delitem(
        app.dependency_overrides,
        require_application,
        raising=False,
    )
    return credentials


# --- key format ---------------------------------------------------------


def test_generated_key_has_expected_format():
    issued = generate_api_key()

    assert issued.api_key.startswith(f"aicp_{issued.credential_id}_")
    assert parse_credential_id(issued.api_key) == issued.credential_id
    assert len(issued.key_sha256) == 64
    # The digest is not the key.
    assert issued.api_key not in issued.key_sha256


def test_generated_keys_are_unique():
    keys = {generate_api_key().api_key for _ in range(100)}

    assert len(keys) == 100


@pytest.mark.parametrize(
    "value",
    [
        "",
        "wrong-key",
        "aicp_0123456789abcdef",
        "aicp_0123456789ABCDEF_" + "a" * 43,
        "aicp_0123456789abcdef_" + "a" * 42,
        "aicp_0123456789abcdef_" + "a" * 43 + "\n",
        "xxxx_0123456789abcdef_" + "a" * 43,
    ],
)
def test_malformed_keys_have_no_credential_id(value):
    assert parse_credential_id(value) is None


# --- request authentication ---------------------------------------------


def test_missing_key_returns_401(real_auth):
    response = chat(None)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_valid_key_allows_inference(real_auth):
    api_key = real_auth.issue("demo-app")

    response = chat(api_key)

    assert response.status_code == 200
    assert response.json()["model"] == "local-small"


def test_malformed_key_returns_401_without_lookup(real_auth):
    response = chat("wrong-key")

    assert response.status_code == 401
    assert real_auth.lookups == 0


def test_unknown_credential_returns_401(real_auth):
    response = chat(generate_api_key().api_key)

    assert response.status_code == 401
    assert real_auth.lookups == 1


def test_wrong_secret_for_known_credential_returns_401(real_auth):
    api_key = real_auth.issue("demo-app")
    credential_id = parse_credential_id(api_key)
    forged = f"aicp_{credential_id}_" + "A" * 43

    response = chat(forged)

    assert response.status_code == 401


def test_spliced_key_from_two_applications_returns_401(real_auth):
    # Another application's credential ID with this caller's secret must not
    # borrow that application's identity.
    demo_key = real_auth.issue("demo-app")
    finance_key = real_auth.issue("finance-assistant")
    finance_id = parse_credential_id(finance_key)
    demo_secret = demo_key.split("_", 2)[2]

    response = chat(f"aicp_{finance_id}_{demo_secret}", "restricted-small")

    assert response.status_code == 401


def test_wrong_authorization_scheme_returns_401(real_auth):
    api_key = real_auth.issue("demo-app")

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers={"Authorization": f"Basic {api_key}"},
    )

    assert response.status_code == 401


def test_revoked_key_returns_401(real_auth):
    api_key = real_auth.issue("demo-app")
    assert chat(api_key).status_code == 200

    real_auth.revoke(api_key)

    assert chat(api_key).status_code == 401


def test_expired_key_returns_401(real_auth):
    expired = real_auth.issue(
        "demo-app",
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    valid = real_auth.issue(
        "demo-app",
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )

    assert chat(expired).status_code == 401
    assert chat(valid).status_code == 200


def test_inactive_application_returns_401(real_auth):
    api_key = real_auth.issue("demo-app")

    real_auth.deactivate_application("demo-app")

    assert chat(api_key).status_code == 401


def test_credential_lookup_failure_fails_closed(real_auth):
    api_key = real_auth.issue("demo-app")
    real_auth.fail = True

    response = chat(api_key)

    assert response.status_code == 503
    assert response.json()["detail"] == "Gateway authentication unavailable."


def test_each_key_maps_to_its_own_application(real_auth):
    demo_key = real_auth.issue("demo-app")
    finance_key = real_auth.issue("finance-assistant")

    # Same model, different decisions: identity comes from the key.
    assert chat(demo_key, "restricted-small").status_code == 403
    assert chat(finance_key, "restricted-small").status_code == 200


def test_identity_comes_from_the_stored_credential(real_auth):
    api_key = real_auth.issue("finance-assistant")
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=api_key)

    identity = asyncio.run(require_application(credentials, real_auth))

    assert identity.application_id == "finance-assistant"


def test_naive_expiry_from_sqlite_is_treated_as_utc():
    stored = StoredCredential(
        credential_id="0123456789abcdef",
        application_id="demo-app",
        key_sha256="0" * 64,
        credential_active=True,
        application_active=True,
        expires_at=datetime(2030, 1, 1),
    )

    assert stored.usable_at(datetime(2029, 12, 31, tzinfo=UTC))
    assert not stored.usable_at(datetime(2030, 1, 1, tzinfo=UTC))


def test_unauthenticated_request_never_reaches_provider(real_auth, monkeypatch):
    provider_calls = []

    def handler(request):
        provider_calls.append(request)
        return httpx.Response(200, json={})

    async def fake_provider_client():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://mock-provider:8001",
        ) as provider:
            yield provider

    monkeypatch.setitem(
        app.dependency_overrides,
        get_provider_client,
        fake_provider_client,
    )

    response = chat(None)

    assert response.status_code == 401
    assert provider_calls == []
