"""In-memory test doubles for the PostgreSQL evidence and credential stores."""

import asyncio
from dataclasses import asdict, replace
from datetime import datetime

from app.credentials import (
    CredentialStoreError,
    StoredCredential,
    generate_api_key,
    key_digest,
    parse_credential_id,
)
from app.evidence import EvidenceRecord, EvidenceStoreError
from app.governance_controls import controls_for_reason
from app.policy_bundle import compute_revision

# The revision of the real policy files: tests configure the gateway to
# expect it, and the test OPA serves a bundle built from the same files.
TEST_POLICY_REVISION = compute_revision()

# Add to every hand-written OPA decision: {"allow": ..., "reason": ..., **POLICY_META}
POLICY_META = {
    "policy_version": "model-access/v1",
    "policy_revision": TEST_POLICY_REVISION,
}


class InMemoryEvidenceWriter:
    """Behaves like PostgresEvidenceStore without a database.

    - write() is async and yields once, like real database I/O.
    - Unmapped reasons and duplicate request IDs raise EvidenceStoreError,
      matching the database constraints.
    - `rows` holds committed records as dicts, shaped like table rows.
    - Set `fail = True` to simulate a database outage.
    - Pass an `events` list to trace "evidence_attempt" and
      "evidence_committed" in order with other calls.
    """

    def __init__(self, events: list[str] | None = None) -> None:
        self.rows: list[dict] = []
        self.fail = False
        self.events = events

    def _trace(self, event: str) -> None:
        if self.events is not None:
            self.events.append(event)

    async def write(self, record: EvidenceRecord) -> None:
        self._trace("evidence_attempt")
        await asyncio.sleep(0)

        if self.fail:
            raise EvidenceStoreError("Simulated evidence commit failure")

        try:
            control_ids = list(controls_for_reason(record.reason))
        except ValueError as exc:
            raise EvidenceStoreError("Unmapped governance reason") from exc

        if any(row["request_id"] == record.request_id for row in self.rows):
            raise EvidenceStoreError("Duplicate request ID")

        self.rows.append({**asdict(record), "control_ids": control_ids})
        self._trace("evidence_committed")


class InMemoryCredentialStore:
    """Behaves like DatabaseCredentialStore without a database.

    - issue() returns a real-format key and stores only its digest.
    - revoke() and deactivate_application() mirror setting is_active false.
    - Set `fail = True` to simulate a database outage during lookup.
    - `lookups` counts get() calls, to prove which paths reach the store.
    """

    def __init__(self) -> None:
        self.credentials: dict[str, StoredCredential] = {}
        self.fail = False
        self.lookups = 0

    def issue(
        self,
        application_id: str,
        *,
        expires_at: datetime | None = None,
    ) -> str:
        issued = generate_api_key()
        self.credentials[issued.credential_id] = StoredCredential(
            credential_id=issued.credential_id,
            application_id=application_id,
            key_sha256=issued.key_sha256,
            credential_active=True,
            application_active=True,
            expires_at=expires_at,
        )
        return issued.api_key

    def register(self, api_key: str, application_id: str) -> None:
        """Store a fixed, well-formed test key (see TEST_KEY constants)."""

        credential_id = parse_credential_id(api_key)
        assert credential_id is not None, "test key must use the aicp_ format"
        self.credentials[credential_id] = StoredCredential(
            credential_id=credential_id,
            application_id=application_id,
            key_sha256=key_digest(api_key),
            credential_active=True,
            application_active=True,
            expires_at=None,
        )

    def revoke(self, api_key: str) -> None:
        credential_id = parse_credential_id(api_key)
        self.credentials[credential_id] = replace(
            self.credentials[credential_id], credential_active=False
        )

    def deactivate_application(self, application_id: str) -> None:
        for credential_id, stored in self.credentials.items():
            if stored.application_id == application_id:
                self.credentials[credential_id] = replace(
                    stored, application_active=False
                )

    async def get(self, credential_id: str) -> StoredCredential | None:
        self.lookups += 1
        await asyncio.sleep(0)

        if self.fail:
            raise CredentialStoreError("Simulated credential lookup failure")

        return self.credentials.get(credential_id)
