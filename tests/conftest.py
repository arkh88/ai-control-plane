"""Shared pytest fixtures for gateway integration tests."""

import hashlib
import json
import os

import httpx
import pytest
from fakes import InMemoryEvidenceWriter

from app.auth import ApplicationIdentity, require_application
from app.evidence import get_evidence_store
from app.main import app as gateway_app
from app.mock_provider import app as mock_app
from app.model_registry import (
    APPLICATION_MODELS,
    MODEL_REGISTRY,
)
from app.policy_client import get_policy_client
from app.provider_client import get_provider_client


@pytest.fixture(autouse=True)
def gateway_settings(monkeypatch):
    """Provide valid startup configuration for tests that run the lifespan.

    Individual tests may override or delete these variables to exercise
    fail-closed configuration handling.
    """

    monkeypatch.setenv(
        "AICP_API_KEY_SHA256",
        hashlib.sha256(b"pytest-default-key").hexdigest(),
    )
    monkeypatch.setenv("AICP_APP_ID", "test-app")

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


@pytest.fixture
def evidence():
    """The in-memory evidence store used by every gateway test."""

    return InMemoryEvidenceWriter()


@pytest.fixture(autouse=True)
def use_mock_provider(gateway_settings, evidence):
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

    def opa_handler(request):
        """Simulate our existing Rego allowlist in tests."""

        payload = json.loads(request.content)
        policy_input = payload["input"]

        app_id = policy_input.get("application_id")
        model_id = policy_input.get("model_id")

        if model_id not in MODEL_REGISTRY:
            reason = "MODEL_NOT_REGISTERED"
        elif app_id not in APPLICATION_MODELS:
            reason = "UNKNOWN_APPLICATION"
        elif model_id not in APPLICATION_MODELS[app_id]:
            reason = "MODEL_NOT_ALLOWED"
        else:
            reason = "ALLOW"

        return httpx.Response(
            200,
            json={
                "result": {
                    "allow": reason == "ALLOW",
                    "reason": reason,
                }
            },
        )

    async def override_policy_client():
        transport = httpx.MockTransport(opa_handler)

        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://opa:8181",
            trust_env=False,
        ) as client:
            yield client

    original = gateway_app.dependency_overrides.copy()

    gateway_app.dependency_overrides[get_provider_client] = override_provider_client
    gateway_app.dependency_overrides[get_policy_client] = override_policy_client
    gateway_app.dependency_overrides[require_application] = override_application

    gateway_app.dependency_overrides[get_evidence_store] = lambda: evidence
    yield

    gateway_app.dependency_overrides.clear()
    gateway_app.dependency_overrides.update(original)
