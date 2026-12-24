"""Readiness reports whether evidence storage and policy evaluation work."""

from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


class HealthyConnection:
    async def execute(self, statement):
        return None


class HealthyEngine:
    @asynccontextmanager
    async def connect(self):
        yield HealthyConnection()


class BrokenEngine:
    @asynccontextmanager
    async def connect(self):
        raise OSError("connection refused")
        yield  # pragma: no cover


def opa_client(handler):
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="http://opa:8181",
    )


def policy_loaded(request):
    assert request.url.path == "/v1/data/aicp/authz/policy_version"
    return httpx.Response(200, json={"result": "model-access/v1"})


@pytest.fixture
def dependencies(monkeypatch):
    def configure(engine, policy_handler):
        monkeypatch.setattr(app.state, "governance_async_engine", engine, raising=False)
        monkeypatch.setattr(
            app.state, "policy_client", opa_client(policy_handler), raising=False
        )

    return configure


def test_ready_when_database_and_policy_are_available(dependencies):
    dependencies(HealthyEngine(), policy_loaded)

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "policy": "ok"},
    }


def test_not_ready_when_database_is_unreachable(dependencies):
    dependencies(BrokenEngine(), policy_loaded)

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["checks"] == {"database": "unavailable", "policy": "ok"}


def test_not_ready_without_database_engine(dependencies):
    dependencies(None, policy_loaded)

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["checks"]["database"] == "unavailable"


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(503),
        lambda request: httpx.Response(200, json={}),
        lambda request: httpx.Response(200, content=b"not json"),
    ],
    ids=["opa-error", "policy-not-loaded", "malformed-response"],
)
def test_not_ready_when_policy_is_unusable(dependencies, handler):
    dependencies(HealthyEngine(), handler)

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["checks"] == {"database": "ok", "policy": "unavailable"}


def test_not_ready_when_opa_times_out(dependencies):
    def timeout(request):
        raise httpx.ReadTimeout("simulated", request=request)

    dependencies(HealthyEngine(), timeout)

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["checks"]["policy"] == "unavailable"


def test_readiness_does_not_leak_error_details(dependencies):
    dependencies(BrokenEngine(), lambda request: httpx.Response(500))

    body = client.get("/health/ready").text

    assert "connection refused" not in body
    assert "Traceback" not in body


def test_liveness_stays_up_when_dependencies_are_down(dependencies):
    dependencies(BrokenEngine(), lambda request: httpx.Response(503))

    assert client.get("/health/live").status_code == 200
