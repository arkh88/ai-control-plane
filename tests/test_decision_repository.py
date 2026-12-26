"""Transactional decision repository tests.

These run the async repository used by the gateway against a migrated
SQLite file through aiosqlite, so they need no PostgreSQL server. The
PostgreSQL CI job runs the same repository against real PostgreSQL.
"""

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.async_decision_repository import (
    AsyncDecisionRepository,
    DecisionRepositoryError,
)
from app.evidence import EvidenceRecord

ROOT = Path(__file__).resolve().parents[1]


class SyncRepository:
    """Run async repository calls from plain synchronous tests."""

    def __init__(self, engine):
        self._repository = AsyncDecisionRepository(engine)

    def write(self, record):
        asyncio.run(self._repository.write(record))

    def get_by_request_id(self, request_id):
        return asyncio.run(self._repository.get_by_request_id(request_id))


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "decisions.db"
    migrate_engine = create_engine(f"sqlite+pysqlite:///{path}")
    config = Config(str(ROOT / "alembic.ini"))

    with migrate_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    migrate_engine.dispose()

    # NullPool: each asyncio.run() gets fresh connections.
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{path}",
        poolclass=NullPool,
    )

    try:
        yield engine
    finally:
        asyncio.run(engine.dispose())


@pytest.fixture
def schema(tmp_path, database):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'decisions.db'}")

    try:
        yield engine
    finally:
        engine.dispose()


def make_record(**changes):
    data = {
        "request_id": str(uuid4()),
        "application_id": "test-app",
        "model_id": "local-small",
        "outcome": "allow",
        "reason": "ALLOW",
        "policy_version": "model-access/v1",
    }
    data.update(changes)
    return EvidenceRecord(**data)


# Test 1: schema exists and excludes sensitive request fields.
def test_decisions_schema_is_minimal(database, schema):
    columns = {col["name"] for col in inspect(schema).get_columns("decisions")}

    assert {
        "evidence_id",
        "request_id",
        "occurred_at",
        "application_id",
        "model_id",
        "outcome",
        "reason",
        "policy_ref",
        "policy_version",
        "policy_revision",
        "control_ids",
    } == columns

    repo = SyncRepository(database)

    assert repo.get_by_request_id(str(uuid4())) is None


# Test 2: a successful write is visible from a new connection.
def test_approved_decision_is_committed(database):
    repo = SyncRepository(database)
    record = make_record()

    repo.write(record)

    saved = repo.get_by_request_id(record.request_id)

    assert saved is not None
    assert saved.evidence_id == record.evidence_id
    assert saved.request_id == record.request_id
    assert saved.outcome == "allow"
    assert saved.reason == "ALLOW"
    assert saved.policy_version == "model-access/v1"
    assert saved.control_ids == (
        "AICP-AC-001",
        "AICP-EV-001",
    )


# Test 3: duplicate request IDs cannot overwrite evidence.
def test_duplicate_request_id_is_rejected(database):
    repo = SyncRepository(database)

    first = make_record()
    duplicate = make_record(
        request_id=first.request_id,
        outcome="deny",
        reason="MODEL_NOT_ALLOWED",
    )

    repo.write(first)

    with pytest.raises(DecisionRepositoryError):
        repo.write(duplicate)

    saved = repo.get_by_request_id(first.request_id)

    assert saved is not None
    assert saved.evidence_id == first.evidence_id
    assert saved.outcome == "allow"


# Test 4: unknown models must still have denial evidence.
def test_unknown_model_denial_can_be_stored(database):
    repo = SyncRepository(database)
    record = make_record(
        model_id="unregistered-model",
        outcome="deny",
        reason="MODEL_NOT_REGISTERED",
    )

    repo.write(record)
    saved = repo.get_by_request_id(record.request_id)

    assert saved is not None
    assert saved.model_id == "unregistered-model"
    assert saved.outcome == "deny"
    assert "AICP-RT-001" in saved.control_ids


# Test 5: OPA errors preserve missing version information.
def test_opa_error_keeps_not_reported_version(database):
    repo = SyncRepository(database)
    record = make_record(
        outcome="error",
        reason="POLICY_EVALUATION_ERROR",
        policy_version="not_reported",
    )

    repo.write(record)
    saved = repo.get_by_request_id(record.request_id)

    assert saved is not None
    assert saved.outcome == "error"
    assert saved.policy_version == "not_reported"
    assert saved.control_ids == (
        "AICP-FC-001",
        "AICP-EV-001",
    )


# Test 6: the database rejects unsupported outcome values.
def test_invalid_outcome_is_rejected(database):
    repo = SyncRepository(database)
    record = make_record(outcome="unsupported")

    with pytest.raises(DecisionRepositoryError):
        repo.write(record)

    assert repo.get_by_request_id(record.request_id) is None


# Test 7: unknown governance reasons fail rather than vanish.
def test_unmapped_reason_is_rejected(database):
    repo = SyncRepository(database)
    record = make_record(reason="UNKNOWN_CONTROL_REASON")

    with pytest.raises(DecisionRepositoryError):
        repo.write(record)

    assert repo.get_by_request_id(record.request_id) is None


# Test 8: storage failures are surfaced to the caller.
def test_missing_decision_table_raises_repository_error():
    # Deliberately omit migrations to simulate unusable storage.
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=NullPool)

    try:
        repo = SyncRepository(engine)

        with pytest.raises(DecisionRepositoryError):
            repo.write(make_record())
    finally:
        asyncio.run(engine.dispose())
