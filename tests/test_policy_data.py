"""policies/data.json is the single source of truth for model access.

These tests prove that the Python route table, the real OPA policy and the
gateway all follow the same file, and that a malformed file is rejected.
"""

import json
from itertools import product

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import ApplicationIdentity, require_application
from app.main import app
from app.model_registry import (
    MODEL_ACCESS_DATA,
    MODEL_REGISTRY,
    POLICY_DATA_PATH,
    load_model_access_data,
)
from app.policy_client import OPA_DECISION_PATH

client = TestClient(app)

APPLICATIONS = sorted(MODEL_ACCESS_DATA.applications)
MODELS = sorted(MODEL_ACCESS_DATA.models)


def expected_reason(app_id: str, model_id: str) -> str:
    """The decision data.json implies, computed independently of Rego."""

    if model_id not in MODEL_ACCESS_DATA.models:
        return "MODEL_NOT_REGISTERED"

    if app_id not in MODEL_ACCESS_DATA.applications:
        return "UNKNOWN_APPLICATION"

    if model_id not in MODEL_ACCESS_DATA.applications[app_id].models:
        return "MODEL_NOT_ALLOWED"

    return "ALLOW"


def test_route_table_matches_data_file():
    assert set(MODEL_REGISTRY) == set(MODELS)

    for model_id, registration in MODEL_REGISTRY.items():
        assert registration.provider_id == (MODEL_ACCESS_DATA.models[model_id].provider)


@pytest.mark.parametrize(
    ("app_id", "model_id"),
    list(product([*APPLICATIONS, "unknown-app"], [*MODELS, "unknown-model"])),
)
def test_real_opa_decision_matches_data_file(opa_server, app_id, model_id):
    response = httpx.post(
        opa_server.url + OPA_DECISION_PATH,
        json={"input": {"application_id": app_id, "model_id": model_id}},
        timeout=2,
        trust_env=False,
    )
    decision = response.json()["result"]
    reason = expected_reason(app_id, model_id)

    assert decision["reason"] == reason
    assert decision["allow"] is (reason == "ALLOW")
    assert decision["policy_version"] == "model-access/v1"


@pytest.mark.parametrize(
    ("app_id", "model_id", "status"),
    [
        ("finance-assistant", "restricted-small", 200),
        ("demo-app", "restricted-small", 403),
        ("demo-app", "unknown-model", 404),
    ],
)
def test_gateway_enforces_data_file(monkeypatch, evidence, app_id, model_id, status):
    monkeypatch.setitem(
        app.dependency_overrides,
        require_application,
        lambda: ApplicationIdentity(application_id=app_id),
    )

    response = client.post(
        "/v1/chat/completions",
        json={
            "model": model_id,
            "messages": [{"role": "user", "content": "Data file test"}],
            "stream": False,
        },
    )

    assert response.status_code == status
    assert evidence.rows[0]["reason"] == expected_reason(app_id, model_id)


def write_data(tmp_path, model_access):
    path = tmp_path / "data.json"
    path.write_text(json.dumps({"aicp": {"model_access": model_access}}))
    return path


@pytest.mark.parametrize(
    "model_access",
    [
        # Application grants a model that is not registered.
        {
            "models": {"local-small": {"provider": "mock-provider"}},
            "applications": {"demo-app": {"models": ["ghost-model"]}},
        },
        # Provider the gateway cannot route to.
        {
            "models": {"local-small": {"provider": "https://evil.example"}},
            "applications": {},
        },
        # Unexpected field (typo or injected setting).
        {
            "models": {"local-small": {"provider": "mock-provider", "url": "x"}},
            "applications": {},
        },
        # Required section missing.
        {"models": {}},
    ],
    ids=["unregistered-grant", "unknown-provider", "extra-field", "missing-section"],
)
def test_invalid_data_file_is_rejected(tmp_path, model_access):
    with pytest.raises(RuntimeError, match="Invalid policy data file"):
        load_model_access_data(write_data(tmp_path, model_access))


def test_unreadable_data_file_is_rejected(tmp_path):
    path = tmp_path / "data.json"
    path.write_text("{ not json")

    with pytest.raises(RuntimeError, match="Invalid policy data file"):
        load_model_access_data(path)


def test_shipped_data_file_is_valid():
    assert load_model_access_data(POLICY_DATA_PATH) == MODEL_ACCESS_DATA
