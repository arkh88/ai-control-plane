"""Administrator authentication and the admin API (P10).

Application keys and administrator keys come from one disposable SQLite
database, read through the real stores the gateway uses, so these tests
prove that the two credential types cannot stand in for each other.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.admin_auth import (
    AdminCredentialStoreError,
    DatabaseAdminCredentialStore,
    get_admin_credential_store,
    get_admin_engine,
    parse_admin_credential_id,
)
from app.auth import require_application
from app.cli import (
    issue_admin_key,
    issue_key,
    list_admin_keys,
    main,
    revoke_admin_key,
)
from app.credentials import (
    DatabaseCredentialStore,
    get_credential_store,
    parse_credential_id,
)
from app.governance_models import AdminCredential, Base
from app.main import app

ADMIN_ROUTES = [
    ("GET", "/admin/v1/whoami"),
    ("GET", "/admin/v1/credentials"),
    ("POST", "/admin/v1/credentials/0123456789abcdef/revoke"),
]


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "admin.db"
    engine = create_engine(f"sqlite+pysqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    return path


@pytest.fixture
def engine(db_path):
    engine = create_engine(f"sqlite+pysqlite:///{db_path}")
    yield engine
    engine.dispose()


@pytest.fixture
def client(monkeypatch, db_path):
    """Gateway whose application and admin routes both use the test database."""

    async_engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool
    )
    overrides = {
        get_admin_engine: lambda: async_engine,
        get_admin_credential_store: lambda: DatabaseAdminCredentialStore(async_engine),
        get_credential_store: lambda: DatabaseCredentialStore(async_engine),
    }
    for dependency, override in overrides.items():
        monkeypatch.setitem(app.dependency_overrides, dependency, override)
    # Real application authentication too, not the test identity.
    monkeypatch.delitem(app.dependency_overrides, require_application, raising=False)
    return TestClient(app)


@pytest.fixture
def keys(engine):
    """One application key and one administrator key of each role."""

    return {
        "application": issue_key(engine, "demo-app"),
        "admin": issue_admin_key(engine, "alice", role="admin"),
        "auditor": issue_admin_key(engine, "bob", role="auditor"),
    }


def bearer(key) -> dict[str, str]:
    value = key if isinstance(key, str) else key.api_key
    return {"Authorization": f"Bearer {value}"}


def chat(client, key):
    return client.post(
        "/v1/chat/completions",
        json={"model": "local-small", "messages": [{"role": "user", "content": "hi"}]},
        headers=bearer(key),
    )


# --- the two credential types never substitute for each other ---------------


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
def test_application_key_cannot_reach_admin_routes(client, keys, method, path):
    response = client.request(method, path, headers=bearer(keys["application"]))

    assert response.status_code == 401
    # The application key itself still works where it belongs.
    assert chat(client, keys["application"]).status_code == 200


@pytest.mark.parametrize("role", ["admin", "auditor"])
def test_admin_key_cannot_be_used_for_inference(client, keys, role):
    assert chat(client, keys[role]).status_code == 401


def test_key_parsers_accept_only_their_own_prefix(keys):
    application_key = keys["application"].api_key
    admin_key = keys["admin"].api_key

    assert parse_credential_id(application_key) is not None
    assert parse_admin_credential_id(application_key) is None
    assert parse_admin_credential_id(admin_key) is not None
    assert parse_credential_id(admin_key) is None


def test_admin_id_in_application_format_is_rejected(client, keys):
    # The admin credential ID and secret, relabelled as an application key.
    relabelled = keys["admin"].api_key.replace("aicpadm_", "aicp_", 1)

    assert chat(client, relabelled).status_code == 401


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
def test_missing_admin_key_returns_401(client, method, path):
    response = client.request(method, path)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


# --- roles ---------------------------------------------------------------------


@pytest.mark.parametrize(("role", "name"), [("admin", "alice"), ("auditor", "bob")])
def test_whoami_reports_name_and_role(client, keys, role, name):
    response = client.get("/admin/v1/whoami", headers=bearer(keys[role]))

    assert response.status_code == 200
    assert response.json() == {
        "credential_id": keys[role].credential_id,
        "name": name,
        "role": role,
    }


@pytest.mark.parametrize("role", ["admin", "auditor"])
def test_both_roles_can_list_credentials(client, keys, role):
    response = client.get("/admin/v1/credentials", headers=bearer(keys[role]))

    assert response.status_code == 200
    body = response.json()
    assert [c["credential_id"] for c in body] == [keys["application"].credential_id]
    assert body[0]["status"] == "active"
    # Never secrets or digests.
    text = response.text
    assert keys["application"].api_key not in text
    assert keys["application"].key_sha256 not in text


def test_auditor_cannot_revoke(client, keys):
    target = keys["application"].credential_id

    response = client.post(
        f"/admin/v1/credentials/{target}/revoke", headers=bearer(keys["auditor"])
    )

    assert response.status_code == 403
    assert chat(client, keys["application"]).status_code == 200


def test_admin_revokes_and_next_request_is_401(client, keys):
    target = keys["application"].credential_id

    response = client.post(
        f"/admin/v1/credentials/{target}/revoke", headers=bearer(keys["admin"])
    )

    assert response.status_code == 200
    assert response.json() == {
        "credential_id": target,
        "revoked": True,
        "already_revoked": False,
    }
    assert chat(client, keys["application"]).status_code == 401

    again = client.post(
        f"/admin/v1/credentials/{target}/revoke", headers=bearer(keys["admin"])
    )
    assert again.json()["already_revoked"] is True


def test_revoke_unknown_credential_returns_404(client, keys):
    response = client.post(
        "/admin/v1/credentials/0123456789abcdef/revoke", headers=bearer(keys["admin"])
    )

    assert response.status_code == 404


@pytest.mark.parametrize("bad_id", ["not-hex", "0123456789ABCDEF", "' OR 1=1 --"])
def test_malformed_credential_id_is_rejected(client, keys, bad_id):
    response = client.post(
        f"/admin/v1/credentials/{bad_id}/revoke", headers=bearer(keys["admin"])
    )

    assert response.status_code in {404, 422}


def test_list_filter_by_application(client, keys, engine):
    issue_key(engine, "finance-assistant")

    response = client.get(
        "/admin/v1/credentials",
        params={"application": "finance-assistant"},
        headers=bearer(keys["auditor"]),
    )

    assert {c["application_id"] for c in response.json()} == {"finance-assistant"}


# --- administrator key lifecycle -------------------------------------------------


def test_revoked_admin_key_returns_401(client, keys, engine):
    revoke_admin_key(engine, keys["admin"].credential_id)

    response = client.get("/admin/v1/whoami", headers=bearer(keys["admin"]))

    assert response.status_code == 401


def test_expired_admin_key_returns_401(client, keys, engine):
    with Session(engine) as session, session.begin():
        session.execute(
            update(AdminCredential)
            .where(AdminCredential.credential_id == keys["admin"].credential_id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )

    response = client.get("/admin/v1/whoami", headers=bearer(keys["admin"]))

    assert response.status_code == 401


def test_wrong_admin_secret_returns_401(client, keys):
    forged = f"aicpadm_{keys['admin'].credential_id}_" + "A" * 43

    response = client.get("/admin/v1/whoami", headers=bearer(forged))

    assert response.status_code == 401


def test_admin_lookup_failure_fails_closed(client, keys, monkeypatch):
    class BrokenStore:
        async def get(self, credential_id):
            raise AdminCredentialStoreError("down")

    monkeypatch.setitem(
        app.dependency_overrides, get_admin_credential_store, lambda: BrokenStore()
    )

    response = client.get("/admin/v1/whoami", headers=bearer(keys["admin"]))

    assert response.status_code == 503


def test_admin_routes_without_database_fail_closed(monkeypatch):
    # No lifespan has run, so there is no engine.
    for dependency in (get_admin_engine, get_admin_credential_store):
        monkeypatch.delitem(app.dependency_overrides, dependency, raising=False)

    response = TestClient(app).get(
        "/admin/v1/whoami",
        headers=bearer("aicpadm_0123456789abcdef_" + "a" * 43),
    )

    assert response.status_code == 503


# --- operator commands for administrator keys ---------------------------------------


@pytest.fixture
def run_cli(monkeypatch, engine, capsys):
    monkeypatch.setattr("app.cli.database_url_from_env", lambda: None)
    monkeypatch.setattr("app.cli.create_governance_engine", lambda url: engine)

    def run(*args):
        code = main(list(args))
        out, err = capsys.readouterr()
        return code, out, err

    return run


def test_issue_admin_key_prints_only_the_key(run_cli, engine):
    code, out, err = run_cli("issue-admin-key", "carol", "--role", "auditor")

    key = out.strip()
    assert code == 0
    assert parse_admin_credential_id(key) is not None
    assert key not in err
    [info] = list_admin_keys(engine)
    assert (info.name, info.role, info.status) == ("carol", "auditor", "active")


def test_issue_admin_key_requires_a_known_role(run_cli):
    with pytest.raises(SystemExit) as exit_info:
        run_cli("issue-admin-key", "carol", "--role", "root")

    assert exit_info.value.code == 2


@pytest.mark.parametrize("name", ["", "bad name", "x" * 65, "_leading", "a;b"])
def test_issue_admin_key_refuses_bad_names(run_cli, name):
    code, out, _ = run_cli("issue-admin-key", name, "--role", "admin")

    assert code == 2
    assert out == ""


def test_list_and_revoke_admin_keys(run_cli, keys):
    code, out, _ = run_cli("revoke-admin-key", keys["auditor"].credential_id)
    assert code == 0

    code, out, err = run_cli("list-admin-keys")
    lines = out.splitlines()

    assert lines[0].split("\t") == [
        "CREDENTIAL_ID",
        "NAME",
        "ROLE",
        "STATUS",
        "CREATED",
        "EXPIRES",
    ]
    statuses = {line.split("\t")[1]: line.split("\t")[3] for line in lines[1:]}
    assert statuses == {"alice": "active", "bob": "revoked"}
    for key in (keys["admin"], keys["auditor"]):
        assert key.api_key not in out + err
        assert key.key_sha256 not in out + err


def test_revoke_unknown_admin_key_exits_2(run_cli):
    code, _, err = run_cli("revoke-admin-key", "0123456789abcdef")

    assert code == 2
    assert "not found" in err
