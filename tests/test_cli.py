"""Operator commands: rotate, revoke, list, (de)activate and seed (P9).

Commands run against a disposable SQLite file built from the ORM models.
The last tests run the gateway with the real DatabaseCredentialStore on
that same file, so "revoke, then the next request is 401" is proven
end to end, not only in a fake.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.auth import require_application
from app.cli import (
    CommandError,
    issue_key,
    list_keys,
    main,
    revoke_key,
    rotate_key,
    seed,
    set_application_active,
)
from app.credentials import DatabaseCredentialStore, get_credential_store
from app.governance_models import ApiCredential, Application, Base, Model
from app.main import app

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "cli.db"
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
def run_cli(monkeypatch, engine, capsys):
    """Run `python -m app.cli ...` against the test database."""

    monkeypatch.setattr("app.cli.database_url_from_env", lambda: None)
    monkeypatch.setattr("app.cli.create_governance_engine", lambda url: engine)

    def run(*args):
        code = main(list(args))
        out, err = capsys.readouterr()
        return code, out, err

    return run


def credential(engine, credential_id):
    with Session(engine) as session:
        return session.get(ApiCredential, credential_id)


# --- revoke-key ------------------------------------------------------------


def test_revoke_key_records_when(engine):
    issued = issue_key(engine, "demo-app")

    assert revoke_key(engine, issued.credential_id, now=NOW) is True

    row = credential(engine, issued.credential_id)
    assert row.is_active is False
    assert row.revoked_at.replace(tzinfo=UTC) == NOW


def test_revoke_key_is_idempotent(engine):
    issued = issue_key(engine, "demo-app")
    revoke_key(engine, issued.credential_id, now=NOW)

    assert (
        revoke_key(engine, issued.credential_id, now=NOW + timedelta(hours=1)) is False
    )
    # The first revocation time is kept.
    assert (
        credential(engine, issued.credential_id).revoked_at.replace(tzinfo=UTC) == NOW
    )


def test_revoke_unknown_key_is_refused(run_cli):
    code, out, err = run_cli("revoke-key", "0123456789abcdef")

    assert code == 2
    assert "not found" in err


# --- rotate-key ------------------------------------------------------------


def test_rotate_without_grace_revokes_old_key(engine):
    old = issue_key(engine, "finance-assistant")

    new = rotate_key(engine, old.credential_id, now=NOW)

    assert new.credential_id != old.credential_id
    assert credential(engine, old.credential_id).is_active is False
    replacement = credential(engine, new.credential_id)
    assert replacement.application_id == "finance-assistant"
    assert replacement.is_active is True


def test_rotate_with_grace_keeps_old_key_until_grace_ends(engine):
    old = issue_key(engine, "demo-app")

    rotate_key(engine, old.credential_id, grace_hours=24, now=NOW)

    row = credential(engine, old.credential_id)
    assert row.is_active is True
    assert row.expires_at.replace(tzinfo=UTC) == NOW + timedelta(hours=24)


def test_rotate_grace_never_extends_an_earlier_expiry(engine):
    old = issue_key(engine, "demo-app", expires_in_days=1, now=NOW)

    rotate_key(engine, old.credential_id, grace_hours=72, now=NOW)

    assert credential(engine, old.credential_id).expires_at.replace(
        tzinfo=UTC
    ) == NOW + timedelta(days=1)


@pytest.mark.parametrize("state", ["revoked", "expired", "application-inactive"])
def test_rotate_refuses_keys_that_are_not_active(engine, state):
    old = issue_key(engine, "demo-app", expires_in_days=1, now=NOW)
    later = NOW
    if state == "revoked":
        revoke_key(engine, old.credential_id, now=NOW)
    elif state == "expired":
        later = NOW + timedelta(days=2)
    else:
        set_application_active(engine, "demo-app", False)

    with pytest.raises(CommandError, match=state):
        rotate_key(engine, old.credential_id, now=later)


@pytest.mark.parametrize("hours", [-1, 721])
def test_rotate_refuses_bad_grace(engine, hours):
    old = issue_key(engine, "demo-app")

    with pytest.raises(CommandError, match="grace-hours"):
        rotate_key(engine, old.credential_id, grace_hours=hours)


def test_rotate_cli_prints_only_the_new_key(run_cli, engine):
    old = issue_key(engine, "demo-app")

    code, out, err = run_cli("rotate-key", old.credential_id)

    assert code == 0
    new_key = out.strip()
    assert new_key.startswith("aicp_") and old.api_key != new_key
    assert "revoked now" in err
    assert new_key not in err


# --- list-keys ---------------------------------------------------------------


def test_list_keys_shows_status_and_never_secrets(engine, run_cli):
    active = issue_key(engine, "demo-app")
    revoked = issue_key(engine, "demo-app")
    revoke_key(engine, revoked.credential_id)
    expiring = issue_key(engine, "finance-assistant", expires_in_days=1, now=NOW)

    statuses = {
        k.credential_id: k.status
        for k in list_keys(engine, now=NOW + timedelta(days=2))
    }
    assert statuses == {
        active.credential_id: "active",
        revoked.credential_id: "revoked",
        expiring.credential_id: "expired",
    }

    code, out, err = run_cli("list-keys", "--application", "demo-app")
    assert code == 0
    assert out.splitlines()[0].startswith("CREDENTIAL_ID\tAPPLICATION\tSTATUS")
    assert active.credential_id in out and expiring.credential_id not in out
    for secret in (active.api_key, active.key_sha256, revoked.key_sha256):
        assert secret not in out + err


# --- applications ------------------------------------------------------------


def test_deactivate_application_marks_its_keys(engine):
    first = issue_key(engine, "demo-app")
    other = issue_key(engine, "finance-assistant")

    set_application_active(engine, "demo-app", False)

    statuses = {k.credential_id: k.status for k in list_keys(engine)}
    assert statuses[first.credential_id] == "application-inactive"
    assert statuses[other.credential_id] == "active"

    set_application_active(engine, "demo-app", True)
    assert {k.status for k in list_keys(engine)} == {"active"}


def test_activate_refuses_application_not_in_policy_data(engine):
    with pytest.raises(CommandError, match="not in policies/data.json"):
        set_application_active(engine, "unregistered-app", True)


def test_deactivate_unknown_application_is_refused(run_cli):
    code, _, err = run_cli("deactivate-application", "demo-app")

    assert code == 2
    assert "not found" in err


# --- seed ----------------------------------------------------------------------


def test_seed_adds_applications_and_models_from_data_file(engine):
    report = seed(engine)

    with Session(engine) as session:
        applications = {a.application_id for a in session.scalars(select(Application))}
        models = {m.model_id: m.provider_id for m in session.scalars(select(Model))}

    assert applications == {"demo-app", "test-app", "finance-assistant"}
    assert models == {
        "local-small": "mock-provider",
        "restricted-small": "mock-provider",
    }
    assert sorted(report.applications_added) == sorted(applications)


def test_seed_is_idempotent(engine):
    seed(engine)

    report = seed(engine)

    assert report.applications_added == [] and report.models_added == []


def test_seed_deactivates_entries_removed_from_data_file(engine):
    with Session(engine) as session, session.begin():
        session.add(Application(application_id="retired-app", display_name="Retired"))
        session.add(Model(model_id="retired-model", provider_id="mock-provider"))

    report = seed(engine)

    assert report.applications_deactivated == ["retired-app"]
    assert report.models_deactivated == ["retired-model"]
    with Session(engine) as session:
        # Deactivated, never deleted: history is kept.
        assert session.get(Application, "retired-app").is_active is False
        assert session.get(Model, "retired-model").is_active is False


def test_seed_does_not_reactivate_a_deactivated_application(engine):
    seed(engine)
    set_application_active(engine, "demo-app", False)

    seed(engine)

    with Session(engine) as session:
        assert session.get(Application, "demo-app").is_active is False


# --- end to end: commands change what the gateway accepts ----------------------


@pytest.fixture
def gateway(monkeypatch, db_path):
    """Gateway authenticating against the test database, not a fake."""

    async_engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool
    )
    monkeypatch.delitem(app.dependency_overrides, require_application, raising=False)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_credential_store,
        lambda: DatabaseCredentialStore(async_engine),
    )
    client = TestClient(app)

    def chat(api_key, model="local-small"):
        return client.post(
            "/v1/chat/completions",
            json={"model": model, "messages": [{"role": "user", "content": "hi"}]},
            headers={"Authorization": f"Bearer {api_key}"},
        ).status_code

    return chat


def test_revoked_key_returns_401_on_the_next_request(gateway, engine, run_cli):
    issued = issue_key(engine, "demo-app")
    assert gateway(issued.api_key) == 200

    assert run_cli("revoke-key", issued.credential_id)[0] == 0

    assert gateway(issued.api_key) == 401


def test_rotated_key_replaces_the_old_one(gateway, engine, run_cli):
    old = issue_key(engine, "finance-assistant")

    code, out, _ = run_cli("rotate-key", old.credential_id)
    new_key = out.strip()

    assert code == 0
    assert gateway(old.api_key) == 401
    assert gateway(new_key, "restricted-small") == 200


def test_grace_period_keeps_both_keys_working(gateway, engine, run_cli):
    old = issue_key(engine, "demo-app")

    _, out, _ = run_cli("rotate-key", old.credential_id, "--grace-hours", "1")

    assert gateway(old.api_key) == 200
    assert gateway(out.strip()) == 200


def test_deactivated_application_keys_return_401(gateway, engine, run_cli):
    demo = issue_key(engine, "demo-app")
    finance = issue_key(engine, "finance-assistant")

    assert run_cli("deactivate-application", "demo-app")[0] == 0

    assert gateway(demo.api_key) == 401
    assert gateway(finance.api_key) == 200


def test_expired_key_in_database_returns_401(gateway, engine):
    issued = issue_key(engine, "demo-app")
    with Session(engine) as session, session.begin():
        session.execute(
            update(ApiCredential)
            .where(ApiCredential.credential_id == issued.credential_id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )

    assert gateway(issued.api_key) == 401
