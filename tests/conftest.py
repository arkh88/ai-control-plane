"""Shared pytest fixtures for gateway integration tests."""

import os

import httpx
import pytest
from fakes import TEST_POLICY_REVISION, InMemoryCredentialStore, InMemoryEvidenceWriter
from opa_server import OPAServer

from app.auth import ApplicationIdentity, require_application
from app.credentials import get_credential_store
from app.evidence import get_evidence_store
from app.main import app as gateway_app
from app.mock_provider import app as mock_app
from app.policy_client import get_expected_policy_revision, get_policy_client
from app.provider_client import get_provider_client


@pytest.fixture(autouse=True)
def gateway_settings(monkeypatch):
    """Provide valid startup configuration for tests that run the lifespan.

    Individual tests may override or delete these variables to exercise
    fail-closed configuration handling.
    """

    monkeypatch.setenv("AICP_EXPECTED_POLICY_REVISION", TEST_POLICY_REVISION)

    # The lifespan builds a PostgreSQL engine at startup. Building it
    # does not connect, so placeholders are enough for unit tests.
    # Real values (PostgreSQL CI job) are kept.
    for name, value in {
        "AICP_GOVERNANCE_DB_HOST": "postgres.invalid",
        "AICP_GOVERNANCE_DB_USER": "aicp",
        "AICP_GOVERNANCE_DB_PASSWORD": "unit-test-placeholder",
        "AICP_GOVERNANCE_DB_NAME": "aicp_unit",
    }.items():
        if not os.getenv(name):
            monkeypatch.setenv(name, value)


@pytest.fixture(scope="session")
def opa_server():
    """One real OPA for the whole test run, started on first use."""

    server = OPAServer()
    yield server
    server.stop()


@pytest.fixture
def evidence():
    """The in-memory evidence store used by every gateway test."""

    return InMemoryEvidenceWriter()


@pytest.fixture
def credentials():
    """The in-memory credential store behind real authentication.

    Most tests skip authentication (identity "test-app"). Tests that
    remove the require_application override authenticate against this
    store with keys from credentials.issue(...).
    """

    return InMemoryCredentialStore()


@pytest.fixture(autouse=True)
def use_mock_provider(gateway_settings, evidence, credentials, opa_server):
    """Keep gateway tests independent of Docker networking."""

    async def override_provider_client():
        transport = httpx.ASGITransport(app=mock_app)

        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://mock-provider:8001",
            trust_env=False,
        ) as client:
            yield client

    def override_application():
        return ApplicationIdentity(
            application_id="test-app",
        )

    async def override_policy_client():
        # Real OPA with the real policy and policies/data.json.
        async with httpx.AsyncClient(
            base_url=opa_server.url,
            timeout=httpx.Timeout(2.0),
            trust_env=False,
        ) as client:
            yield client

    original = gateway_app.dependency_overrides.copy()

    gateway_app.dependency_overrides[get_provider_client] = override_provider_client
    gateway_app.dependency_overrides[get_policy_client] = override_policy_client
    gateway_app.dependency_overrides[require_application] = override_application

    gateway_app.dependency_overrides[get_evidence_store] = lambda: evidence
    gateway_app.dependency_overrides[get_credential_store] = lambda: credentials
    gateway_app.dependency_overrides[get_expected_policy_revision] = lambda: (
        TEST_POLICY_REVISION
    )
    yield

    gateway_app.dependency_overrides.clear()
    gateway_app.dependency_overrides.update(original)
