"""Startup configuration is validated once and fails closed."""

import hashlib

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.settings import load_settings

VALID_DIGEST = hashlib.sha256(b"settings-test-key").hexdigest()


def test_valid_configuration_loads(monkeypatch):
    monkeypatch.setenv("AICP_API_KEY_SHA256", VALID_DIGEST)
    monkeypatch.setenv("AICP_EVIDENCE_BACKEND", "postgres")
    monkeypatch.setenv("AICP_POLICY_TIMEOUT_SECONDS", "1.5")

    settings = load_settings()

    assert settings.api_key_sha256 == VALID_DIGEST
    assert settings.evidence_backend == "postgres"
    assert settings.policy_timeout_seconds == 1.5
    assert settings.opa_url == "http://opa:8181"


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("AICP_API_KEY_SHA256", "not-a-sha256-digest"),
        ("AICP_APP_ID", "bad app id!"),
        ("AICP_EVIDENCE_BACKEND", "memory"),
        ("OPA_URL", "ftp://opa:8181"),
        ("AICP_PROVIDER_TIMEOUT_SECONDS", "0"),
    ],
)
def test_invalid_value_is_rejected_by_name(monkeypatch, variable, value):
    monkeypatch.setenv(variable, value)

    with pytest.raises(RuntimeError) as error:
        load_settings()

    assert variable in str(error.value)
    # The rejected value must never be echoed into logs.
    assert value not in str(error.value)


@pytest.mark.parametrize(
    "variable",
    ["AICP_API_KEY_SHA256", "AICP_EVIDENCE_BACKEND"],
)
def test_missing_required_value_is_rejected(monkeypatch, variable):
    monkeypatch.delenv(variable, raising=False)

    with pytest.raises(RuntimeError, match=variable):
        load_settings()


def test_invalid_configuration_stops_startup(monkeypatch):
    monkeypatch.setenv("AICP_API_KEY_SHA256", "invalid")

    with pytest.raises(RuntimeError, match="AICP_API_KEY_SHA256"):
        with TestClient(app):
            pass


def test_lifespan_creates_and_closes_shared_clients():
    with TestClient(app):
        policy_client = app.state.policy_client
        provider_client = app.state.provider_client

        assert isinstance(policy_client, httpx.AsyncClient)
        assert isinstance(provider_client, httpx.AsyncClient)
        assert str(policy_client.base_url) == "http://opa:8181"
        assert policy_client.follow_redirects is False

    assert policy_client.is_closed
    assert provider_client.is_closed
    assert app.state.policy_client is None
    assert app.state.provider_client is None
