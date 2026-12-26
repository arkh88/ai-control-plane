"""Tests for policy-version and governance-control evidence."""

import asyncio

import httpx
import pytest
from fakes import TEST_POLICY_REVISION
from fastapi.testclient import TestClient

from app.governance_controls import controls_for_reason
from app.main import app
from app.policy_client import (
    PolicyClientError,
    evaluate_model_access,
    get_policy_client,
)

client = TestClient(app)


# Tests 1-3: control mappings are explicit.
@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("ALLOW", "AICP-AC-001"),
        ("MODEL_NOT_ALLOWED", "AICP-AC-001"),
        ("POLICY_EVALUATION_ERROR", "AICP-FC-001"),
    ],
)
def test_control_mapping(reason, expected):
    assert expected in controls_for_reason(reason)


# Tests 4-6 covered the retired SQLite store. Their PostgreSQL
# equivalents are in test_decision_repository.py.


# Test 7: real gateway enforcement persists OPA's version.
def test_gateway_persists_reported_opa_version(evidence, monkeypatch):

    def handler(request):
        return httpx.Response(
            200,
            json={
                "result": {
                    "allow": True,
                    "reason": "ALLOW",
                    "policy_version": "model-access/v1",
                    "policy_revision": TEST_POLICY_REVISION,
                }
            },
        )

    async def override_policy_client():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://opa:8181",
            trust_env=False,
        ) as opa:
            yield opa

    monkeypatch.setitem(
        app.dependency_overrides,
        get_policy_client,
        override_policy_client,
    )

    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "local-small",
            "messages": [{"role": "user", "content": "Version test"}],
            "stream": False,
        },
    )

    assert response.status_code == 200

    rows = evidence.rows
    assert len(rows) == 1
    assert rows[0]["request_id"] == response.headers["X-Request-ID"]
    assert rows[0]["policy_version"] == "model-access/v1"
    assert "AICP-AC-001" in rows[0]["control_ids"]


# Test 8: unexpected policy versions are rejected by the client.
def test_unexpected_policy_version_is_rejected():
    async def run():
        def handler(request):
            return httpx.Response(
                200,
                json={
                    "result": {
                        "allow": True,
                        "reason": "ALLOW",
                        "policy_version": "model-access/v999",
                        "policy_revision": TEST_POLICY_REVISION,
                    }
                },
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://opa:8181",
        ) as opa:
            await evaluate_model_access(
                client=opa,
                application_id="demo-app",
                model_id="local-small",
                expected_revision=TEST_POLICY_REVISION,
            )

    with pytest.raises(
        PolicyClientError,
        match="invalid policy decision",
    ):
        asyncio.run(run())
