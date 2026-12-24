"""In-memory test double for the PostgreSQL evidence store."""

import asyncio
from dataclasses import asdict

from app.evidence import EvidenceRecord, EvidenceStoreError
from app.governance_controls import controls_for_reason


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
