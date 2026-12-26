"""Credential storage: the database store and the issue-key command.

Uses a disposable SQLite file (sync for the command, aiosqlite for the
gateway's store) built from the ORM models. The same queries run
against real PostgreSQL in test_postgres_schema.py.
"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.cli import CommandError, issue_key, main
from app.credentials import (
    CredentialStoreError,
    DatabaseCredentialStore,
    get_credential_store,
    key_digest,
    parse_credential_id,
)
from app.governance_models import ApiCredential, Application, Base


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "credentials.db"
    engine = create_engine(f"sqlite+pysqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    return path


@pytest.fixture
def sync_engine(db_path):
    engine = create_engine(f"sqlite+pysqlite:///{db_path}")
    yield engine
    engine.dispose()


def lookup(db_path, credential_id):
    async def run():
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool
        )
        try:
            return await DatabaseCredentialStore(engine).get(credential_id)
        finally:
            await engine.dispose()

    return asyncio.run(run())


# --- issue-key ------------------------------------------------------------


def test_issue_key_stores_only_the_digest(sync_engine):
    issued = issue_key(sync_engine, "demo-app")

    with Session(sync_engine) as session:
        row = session.get(ApiCredential, issued.credential_id)
        application = session.get(Application, "demo-app")

    assert row.key_sha256 == key_digest(issued.api_key)
    assert row.application_id == "demo-app"
    assert row.is_active is True
    assert row.expires_at is None
    assert application is not None and application.is_active is True


def test_issue_key_twice_reuses_the_application(sync_engine):
    first = issue_key(sync_engine, "demo-app")
    second = issue_key(sync_engine, "demo-app")

    with Session(sync_engine) as session:
        applications = session.scalars(select(Application)).all()
        credentials = session.scalars(select(ApiCredential)).all()

    assert first.api_key != second.api_key
    assert len(applications) == 1
    assert len(credentials) == 2


def test_issue_key_sets_expiry(sync_engine):
    now = datetime(2027, 1, 1, tzinfo=UTC)

    issued = issue_key(sync_engine, "demo-app", expires_in_days=30, now=now)

    with Session(sync_engine) as session:
        row = session.get(ApiCredential, issued.credential_id)

    assert row.expires_at.replace(tzinfo=UTC) == now + timedelta(days=30)


def test_issue_key_refuses_application_not_in_policy_data(sync_engine):
    with pytest.raises(CommandError, match="not in policies/data.json"):
        issue_key(sync_engine, "unregistered-app")

    with Session(sync_engine) as session:
        assert session.scalars(select(ApiCredential)).all() == []


def test_issue_key_refuses_inactive_application(sync_engine):
    issue_key(sync_engine, "demo-app")
    with Session(sync_engine) as session, session.begin():
        session.execute(update(Application).values(is_active=False))

    with pytest.raises(CommandError, match="inactive"):
        issue_key(sync_engine, "demo-app")


@pytest.mark.parametrize("days", [0, -1])
def test_issue_key_refuses_non_positive_expiry(sync_engine, days):
    with pytest.raises(CommandError, match="at least 1"):
        issue_key(sync_engine, "demo-app", expires_in_days=days)


def test_cli_prints_only_the_key_on_stdout(monkeypatch, sync_engine, capsys):
    monkeypatch.setattr("app.cli.database_url_from_env", lambda: None)
    monkeypatch.setattr("app.cli.create_governance_engine", lambda url: sync_engine)

    assert main(["issue-key", "demo-app"]) == 0

    out, err = capsys.readouterr()
    api_key = out.strip()
    assert parse_credential_id(api_key) is not None
    assert "not shown again" in err
    assert api_key not in err


def test_cli_refusal_exits_2(monkeypatch, sync_engine, capsys):
    monkeypatch.setattr("app.cli.database_url_from_env", lambda: None)
    monkeypatch.setattr("app.cli.create_governance_engine", lambda url: sync_engine)

    assert main(["issue-key", "unregistered-app"]) == 2
    assert capsys.readouterr().out == ""


# --- gateway credential store -----------------------------------------------


def test_store_returns_credential_and_application_state(sync_engine, db_path):
    issued = issue_key(sync_engine, "finance-assistant", expires_in_days=7)

    stored = lookup(db_path, issued.credential_id)

    assert stored.application_id == "finance-assistant"
    assert stored.key_sha256 == issued.key_sha256
    assert stored.credential_active and stored.application_active
    assert stored.usable_at(datetime.now(UTC))
    assert not stored.usable_at(datetime.now(UTC) + timedelta(days=8))


def test_store_reflects_revocation(sync_engine, db_path):
    issued = issue_key(sync_engine, "demo-app")
    with Session(sync_engine) as session, session.begin():
        session.execute(
            update(ApiCredential)
            .where(ApiCredential.credential_id == issued.credential_id)
            .values(is_active=False)
        )

    stored = lookup(db_path, issued.credential_id)

    assert stored.credential_active is False
    assert not stored.usable_at(datetime.now(UTC))


def test_store_returns_none_for_unknown_credential(db_path):
    assert lookup(db_path, "0123456789abcdef") is None


def test_store_failure_raises_credential_store_error(tmp_path):
    async def run():
        # No tables: the query fails like an unreachable database.
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{tmp_path / 'empty.db'}", poolclass=NullPool
        )
        try:
            await DatabaseCredentialStore(engine).get("0123456789abcdef")
        finally:
            await engine.dispose()

    with pytest.raises(CredentialStoreError):
        asyncio.run(run())


def test_missing_engine_fails_closed():
    class State:
        governance_async_engine = None

    class App:
        state = State()

    class FakeRequest:
        app = App()

    with pytest.raises(HTTPException) as error:
        get_credential_store(FakeRequest())

    assert error.value.status_code == 503
