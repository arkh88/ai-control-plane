"""Governance evidence persistence and enforcement tests."""

import json
from uuid import UUID

import httpx
import pytest
from fakes import POLICY_META
from fastapi.testclient import TestClient

from app.main import app
from app.policy_client import get_policy_client
from app.provider_client import get_provider_client

client = TestClient(app)


def payload(model="local-small", content="Hello"):
    return {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "stream": False,
    }


@pytest.fixture
def evidence_lab(evidence, monkeypatch):
    provider_calls = []
    events = []

    state = {"opa_handler": None}

    def opa_handler(request):
        events.append("opa")

        if state["opa_handler"] is not None:
            return state["opa_handler"](request)

        return httpx.Response(
            200,
            json={
                "result": {
                    "allow": True,
                    "reason": "ALLOW",
                    **POLICY_META,
                }
            },
        )

    def provider_handler(request):
        # Evidence must already be committed when the provider is called.
        assert len(evidence.rows) >= 1

        events.append("provider")
        provider_calls.append(request)

        forwarded = json.loads(request.content)

        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-day20",
                "object": "chat.completion",
                "created": 1700000000,
                "model": forwarded["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "Evidence-backed response",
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

    return {
        "evidence": evidence,
        "calls": provider_calls,
        "events": events,
        "state": state,
    }


# 1. Evidence is committed before provider execution.
def test_allow_committed_before_provider(evidence_lab):
    lab = evidence_lab

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
    )

    assert response.status_code == 200
    assert lab["events"] == ["opa", "provider"]
    assert len(lab["calls"]) == 1

    rows = lab["evidence"].rows
    assert len(rows) == 1

    record = rows[0]
    assert UUID(record["evidence_id"]).version == 4
    assert record["request_id"] == response.headers["X-Request-ID"]
    assert record["application_id"] == "test-app"
    assert record["model_id"] == "local-small"
    assert record["outcome"] == "allow"
    assert record["reason"] == "ALLOW"
    assert record["policy_ref"] == "aicp.authz.decision"
    assert record["occurred_at"]


# 2. Explicit policy denials are persisted.
def test_deny_is_persisted_without_inference(evidence_lab):
    lab = evidence_lab

    lab["state"]["opa_handler"] = lambda request: httpx.Response(
        200,
        json={
            "result": {
                "allow": False,
                "reason": "MODEL_NOT_ALLOWED",
                **POLICY_META,
            }
        },
    )

    response = client.post(
        "/v1/chat/completions",
        json=payload("restricted-small"),
    )

    assert response.status_code == 403
    assert lab["calls"] == []
    assert lab["events"] == ["opa"]

    rows = lab["evidence"].rows
    assert len(rows) == 1
    assert rows[0]["outcome"] == "deny"
    assert rows[0]["reason"] == "MODEL_NOT_ALLOWED"


# 3. Unknown model denials retain their reason.
def test_unknown_model_evidence(evidence_lab):
    lab = evidence_lab

    lab["state"]["opa_handler"] = lambda request: httpx.Response(
        200,
        json={
            "result": {
                "allow": False,
                "reason": "MODEL_NOT_REGISTERED",
                **POLICY_META,
            }
        },
    )

    response = client.post(
        "/v1/chat/completions",
        json=payload("unknown-model"),
    )

    assert response.status_code == 404
    assert lab["calls"] == []

    record = lab["evidence"].rows[0]
    assert record["outcome"] == "deny"
    assert record["reason"] == "MODEL_NOT_REGISTERED"


# 4. Policy evaluation failures are persisted.
def test_opa_timeout_evidence(evidence_lab):
    lab = evidence_lab

    def timeout(request):
        raise httpx.ReadTimeout(
            "Simulated OPA timeout",
            request=request,
        )

    lab["state"]["opa_handler"] = timeout

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
    )

    assert response.status_code == 503
    assert lab["calls"] == []

    record = lab["evidence"].rows[0]
    assert record["outcome"] == "error"
    assert record["reason"] == "POLICY_EVALUATION_ERROR"


# 5. Malformed OPA decisions produce error evidence.
def test_invalid_opa_decision_evidence(evidence_lab):
    lab = evidence_lab

    lab["state"]["opa_handler"] = lambda request: httpx.Response(200, json={})

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
    )

    assert response.status_code == 503
    assert lab["calls"] == []

    record = lab["evidence"].rows[0]
    assert record["outcome"] == "error"


# 6. OPA approval cannot bypass routing controls.
def test_route_failure_is_persisted(evidence_lab):
    lab = evidence_lab

    response = client.post(
        "/v1/chat/completions",
        json=payload("unknown-model"),
    )

    assert response.status_code == 503
    assert lab["calls"] == []

    record = lab["evidence"].rows[0]
    assert record["outcome"] == "error"
    assert record["reason"] == "ROUTE_UNAVAILABLE"


# 7. Missing evidence storage prevents inference.
def test_evidence_write_failure_blocks_inference(evidence_lab):
    lab = evidence_lab
    lab["evidence"].fail = True

    response = client.post(
        "/v1/chat/completions",
        json=payload(),
    )

    assert response.status_code == 503
    assert response.json()["detail"] == ("Governance evidence unavailable.")
    assert lab["events"] == ["opa"]
    assert lab["calls"] == []


# 8. Records are unique and exclude sensitive content.
def test_persistence_ids_and_data_minimization(evidence_lab):
    lab = evidence_lab
    secret = "DAY20_FAKE_API_SECRET"
    prompt = "DAY20_PRIVATE_PROMPT_CONTENT"

    responses = [
        client.post(
            "/v1/chat/completions",
            json=payload(content=prompt),
            headers={"Authorization": f"Bearer {secret}"},
        )
        for _ in range(2)
    ]

    assert all(r.status_code == 200 for r in responses)
    assert len(lab["calls"]) == 2

    rows = lab["evidence"].rows
    assert len(rows) == 2

    response_ids = {response.headers["X-Request-ID"] for response in responses}
    evidence_ids = {row["evidence_id"] for row in rows}
    stored_request_ids = {row["request_id"] for row in rows}

    assert len(response_ids) == 2
    assert len(evidence_ids) == 2
    assert stored_request_ids == response_ids

    serialized = json.dumps(rows)

    assert secret not in serialized
    assert prompt not in serialized
