"""Startup configuration is validated once and fails closed."""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.settings import load_settings


def test_valid_configuration_loads(monkeypatch):
    monkeypatch.setenv("AICP_POLICY_TIMEOUT_SECONDS", "1.5")

    settings = load_settings()

    assert settings.policy_timeout_seconds == 1.5
    assert settings.opa_url == "http://opa:8181"


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("MOCK_PROVIDER_URL", "file:///etc/passwd"),
        ("AICP_POLICY_TIMEOUT_SECONDS", "999"),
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


def test_api_keys_are_not_configuration(monkeypatch):
    # P8: keys live in the database. An old .env value is ignored.
    monkeypatch.setenv("AICP_API_KEY_SHA256", "0" * 64)

    settings = load_settings()

    assert not hasattr(settings, "api_key_sha256")
    assert not hasattr(settings, "app_id")


@pytest.mark.parametrize(
    "value",
    ["", "model-access/v1", "sha256:abc", "sha256:" + "G" * 64, "md5:" + "0" * 64],
)
def test_expected_policy_revision_must_be_a_sha256_digest(monkeypatch, value):
    monkeypatch.setenv("AICP_EXPECTED_POLICY_REVISION", value)

    with pytest.raises(RuntimeError, match="AICP_EXPECTED_POLICY_REVISION"):
        load_settings()


def test_missing_expected_policy_revision_stops_startup(monkeypatch):
    monkeypatch.delenv("AICP_EXPECTED_POLICY_REVISION")

    with pytest.raises(RuntimeError, match="AICP_EXPECTED_POLICY_REVISION"):
        with TestClient(app):
            pass


def test_gateway_files_must_match_expected_policy_revision(monkeypatch):
    # A bundle built from other files than the gateway image: refuse to start.
    monkeypatch.setenv("AICP_EXPECTED_POLICY_REVISION", "sha256:" + "0" * 64)

    with pytest.raises(RuntimeError, match="Rebuild the bundle"):
        with TestClient(app):
            pass


def test_invalid_configuration_stops_startup(monkeypatch):
    monkeypatch.setenv("OPA_URL", "not-a-url")

    with pytest.raises(RuntimeError, match="OPA_URL"):
        with TestClient(app):
            pass


def test_missing_database_configuration_stops_startup(monkeypatch):
    # PostgreSQL is the only evidence store, so the gateway must not
    # start without its connection settings.
    monkeypatch.delenv("AICP_GOVERNANCE_DB_HOST", raising=False)

    with pytest.raises(RuntimeError, match="AICP_GOVERNANCE_DB_HOST"):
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
    assert app.state.governance_async_engine is None
