"""Readiness reports whether evidence storage and policy evaluation work."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fakes import TEST_POLICY_REVISION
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
    assert request.url.path == "/v1/data/aicp/authz/policy_revision"
    return httpx.Response(200, json={"result": TEST_POLICY_REVISION})


def serves(revision):
    def handler(request):
        return httpx.Response(200, json={"result": revision})

    return handler


@pytest.fixture
def dependencies(monkeypatch):
    def configure(engine, policy_handler, expected=TEST_POLICY_REVISION):
        settings = (
            None
            if expected is None
            else SimpleNamespace(expected_policy_revision=expected)
        )
        monkeypatch.setattr(app.state, "settings", settings, raising=False)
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


# P11: OPA must serve exactly the reviewed policy bundle.
@pytest.mark.parametrize(
    "served",
    ["sha256:" + "0" * 64, "unbundled", None, ""],
)
def test_not_ready_when_opa_serves_another_policy_revision(dependencies, served):
    dependencies(HealthyEngine(), serves(served))

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["checks"] == {"database": "ok", "policy": "unavailable"}


def test_not_ready_without_settings(dependencies):
    dependencies(HealthyEngine(), policy_loaded, expected=None)

    response = client.get("/health/ready")

    assert response.status_code == 503
