"""Governance evidence record and the evidence-store dependency."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, Protocol
from uuid import uuid4

from fastapi import HTTPException, Request

EvidenceOutcome = Literal["allow", "deny", "error"]


class EvidenceStoreError(Exception):
    """Governance evidence could not be committed."""


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    request_id: str
    application_id: str
    model_id: str
    outcome: EvidenceOutcome
    reason: str

    evidence_id: str = field(default_factory=lambda: str(uuid4()))
    occurred_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    policy_ref: str = "aicp.authz.decision"
    policy_version: str = "not_reported"
    policy_revision: str = "not_reported"


class AsyncEvidenceWriter(Protocol):
    """Asynchronous evidence-writing contract."""

    async def write(self, record: EvidenceRecord) -> None:
        """Commit the record or raise an evidence error."""
        ...


def get_evidence_store(request: Request) -> AsyncEvidenceWriter:
    """Return the PostgreSQL evidence store, or fail closed."""

    from app.postgres_evidence import PostgresEvidenceStore

    engine = getattr(request.app.state, "governance_async_engine", None)

    if engine is None:
        raise HTTPException(
            status_code=503,
            detail="Governance evidence unavailable.",
        )

    return PostgresEvidenceStore(engine)
