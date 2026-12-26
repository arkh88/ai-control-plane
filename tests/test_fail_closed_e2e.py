"""End-to-end fail-closed security acceptance tests."""

import json
from uuid import UUID

import httpx
import pytest
from fakes import POLICY_META, InMemoryEvidenceWriter
from fastapi.testclient import TestClient

from app.auth import require_application
from app.evidence import get_evidence_store
from app.main import app
from app.policy_client import get_policy_client
from app.provider_client import get_provider_client

client = TestClient(app)
# A fixed, well-formed key registered in the in-memory credential store.
TEST_KEY = "aicp_0000000000000021_" + "d" * 43


def headers():
    return {"Authorization": f"Bearer {TEST_KEY}"}


def payload(model="local-small"):
    return {
        "model": model,
        "messages": [{"role": "user", "content": "Day 21 verification"}],
        "stream": False,
    }


@pytest.fixture
def security_lab(monkeypatch, credentials):
    """Trace OPA, evidence commits, and provider invocations."""

    events = []
    evidence = InMemoryEvidenceWriter(events=events)
    provider_calls = []

    state = {
        "opa": "allow",
        "provider": "ok",
    }

    # Exercise actual API-key authentication, not the
    # shortcut used by most of our older gateway tests.
    monkeypatch.delitem(
        app.dependency_overrides,
        require_application,
        raising=False,
    )

    credentials.register(TEST_KEY, "demo-app")

    def opa_handler(request):
        events.append("opa")
        mode = state["opa"]

        if mode == "timeout":
            raise httpx.ReadTimeout(
                "Simulated OPA timeout",
                request=request,
            )

        if mode == "malformed":
            return httpx.Response(
                200,
                json={
                    "result": {
                        "allow": "true",
                        "reason": "ALLOW",
                        **POLICY_META,
                    }
                },
            )

        if mode == "deny":
            decision = {
                "allow": False,
                "reason": "MODEL_NOT_ALLOWED",
                **POLICY_META,
            }
        elif mode == "unknown_model":
            decision = {
                "allow": False,
                "reason": "MODEL_NOT_REGISTERED",
                **POLICY_META,
            }
        else:
            decision = {
                "allow": True,
                "reason": "ALLOW",
                **POLICY_META,
            }

        return httpx.Response(
            200,
            json={"result": decision},
        )

    def provider_handler(request):
        # This assertion runs before the mock provider
        # processes the request.
        assert "evidence_committed" in events

        rows = evidence.rows
        assert rows
        assert rows[-1]["outcome"] == "allow"

        events.append("provider")
        provider_calls.append(request)

        if state["provider"] == "timeout":
            raise httpx.ReadTimeout(
                "Simulated provider timeout",
                request=request,
            )

        if state["provider"] == "http_error":
            return httpx.Response(
                503,
                json={"detail": "Provider unavailable"},
            )

        forwarded = json.loads(request.content)

        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-day21",
                "object": "chat.completion",
                "created": 1700000000,
                "model": forwarded["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "Approved response",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": None,
            },
        )

    async def override_policy_client():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(opa_handler),
            base_url="http://opa:8181",
            trust_env=False,
        ) as opa:
            yield opa

    async def override_provider_client():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(provider_handler),
            base_url="http://mock-provider:8001",
            trust_env=False,
        ) as provider:
            yield provider

    monkeypatch.setitem(
        app.dependency_overrides,
        get_policy_client,
        override_policy_client,
    )

    monkeypatch.setitem(
        app.dependency_overrides,
        get_provider_client,
        override_provider_client,
    )

    monkeypatch.setitem(
        app.dependency_overrides,
        get_evidence_store,
        lambda: evidence,
    )

    return {
        "evidence": evidence,
        "events": events,
        "calls": provider_calls,
        "state": state,
    }


# 1. Happy path: all controls succeed in the right order.
def test_approved_request_commits_before_inference(security_lab):
    lab = security_lab

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=headers(),
    )

    assert response.status_code == 200
    assert lab["events"] == [
        "opa",
        "evidence_attempt",
        "evidence_committed",
        "provider",
    ]
    assert len(lab["calls"]) == 1

    record = lab["evidence"].rows[0]

    assert record["outcome"] == "allow"
    assert record["reason"] == "ALLOW"
    assert record["application_id"] == "demo-app"
    assert record["model_id"] == "local-small"
    assert record["request_id"] == response.headers["X-Request-ID"]
    assert UUID(record["evidence_id"]).version == 4


# 2. No credentials: never evaluate policy or infer.
def test_missing_auth_blocks_everything(security_lab):
    lab = security_lab

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
    )

    assert response.status_code == 401
    assert lab["events"] == []
    assert lab["calls"] == []
    assert lab["evidence"].rows == []


# 3. OPA denial is recorded, and inference is blocked.
def test_policy_denial_blocks_inference(security_lab):
    lab = security_lab
    lab["state"]["opa"] = "deny"

    response = client.post(
        "/v1/chat/completions",
        json=payload("restricted-small"),
        headers=headers(),
    )

    assert response.status_code == 403
    assert lab["events"] == [
        "opa",
        "evidence_attempt",
        "evidence_committed",
    ]
    assert lab["calls"] == []

    record = lab["evidence"].rows[0]
    assert record["outcome"] == "deny"
    assert record["reason"] == "MODEL_NOT_ALLOWED"


# 4. Unknown model is denied before inference.
def test_unknown_model_blocks_inference(security_lab):
    lab = security_lab
    lab["state"]["opa"] = "unknown_model"

    response = client.post(
        "/v1/chat/completions",
        json=payload("unknown-model"),
        headers=headers(),
    )

    assert response.status_code == 404
    assert lab["calls"] == []

    record = lab["evidence"].rows[0]
    assert record["outcome"] == "deny"
    assert record["reason"] == "MODEL_NOT_REGISTERED"


# 5. OPA timeout fails closed and records an error.
def test_opa_timeout_blocks_inference(security_lab):
    lab = security_lab
    lab["state"]["opa"] = "timeout"

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=headers(),
    )

    assert response.status_code == 503
    assert lab["calls"] == []

    record = lab["evidence"].rows[0]
    assert record["outcome"] == "error"
    assert record["reason"] == "POLICY_EVALUATION_ERROR"


# 6. Malformed OPA response cannot grant access.
def test_malformed_policy_decision_fails_closed(security_lab):
    lab = security_lab
    lab["state"]["opa"] = "malformed"

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=headers(),
    )

    assert response.status_code == 503
    assert lab["calls"] == []

    record = lab["evidence"].rows[0]
    assert record["outcome"] == "error"
    assert record["reason"] == "POLICY_EVALUATION_ERROR"


# 7. OPA cannot authorize an unregistered provider route.
def test_approved_but_unknown_route_blocks_inference(
    security_lab,
):
    lab = security_lab

    # Mock OPA allows, but the trusted route registry does not.
    response = client.post(
        "/v1/chat/completions",
        json=payload("unknown-model"),
        headers=headers(),
    )

    assert response.status_code == 503
    assert lab["calls"] == []

    record = lab["evidence"].rows[0]
    assert record["outcome"] == "error"
    assert record["reason"] == "ROUTE_UNAVAILABLE"


# 8. The essential fail-closed evidence test.
def test_evidence_commit_failure_blocks_inference(
    security_lab,
):
    lab = security_lab
    lab["evidence"].fail = True

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=headers(),
    )

    assert response.status_code == 503
    assert response.json()["detail"] == ("Governance evidence unavailable.")

    assert lab["events"] == [
        "opa",
        "evidence_attempt",
    ]
    assert lab["calls"] == []
    assert lab["evidence"].rows == []


# 9. A provider HTTP error happens after evidence commit.
def test_provider_failure_preserves_allow_evidence(
    security_lab,
):
    lab = security_lab
    lab["state"]["provider"] = "http_error"

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=headers(),
    )

    assert response.status_code == 502
    assert lab["events"] == [
        "opa",
        "evidence_attempt",
        "evidence_committed",
        "provider",
    ]

    assert len(lab["calls"]) == 1
    assert lab["evidence"].rows[0]["outcome"] == "allow"


# 10. Provider timeout also happens after evidence commit.
def test_provider_timeout_preserves_allow_evidence(
    security_lab,
):
    lab = security_lab
    lab["state"]["provider"] = "timeout"

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
        headers=headers(),
    )

    assert response.status_code == 504
    assert lab["events"] == [
        "opa",
        "evidence_attempt",
        "evidence_committed",
        "provider",
    ]

    assert len(lab["calls"]) == 1
    assert lab["evidence"].rows[0]["outcome"] == "allow"
