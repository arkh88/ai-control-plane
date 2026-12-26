"""Database-backed application API keys.

Key format: ``aicp_<credential_id>_<secret>``

- ``credential_id``: 16 lowercase hex characters. Not secret; it is the
  lookup key, so authentication never scans every stored digest.
- ``secret``: 43 URL-safe characters (256 random bits).

Only the SHA-256 digest of the whole key is stored. The key itself is shown
once, when it is issued, and cannot be recovered from the database.
"""

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.governance_models import ApiCredential, Application

# Application keys start with "aicp_", administrator keys with "aicpadm_"
# (app/admin_auth.py). Each parser accepts only its own prefix, so one kind
# of key can never authenticate as the other.
APPLICATION_KEY_PREFIX = "aicp"


def key_pattern(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"{prefix}_([0-9a-f]{{16}})_([A-Za-z0-9_-]{{43}})")


KEY_PATTERN = key_pattern(APPLICATION_KEY_PREFIX)


@dataclass(frozen=True)
class IssuedKey:
    credential_id: str
    api_key: str
    key_sha256: str


@dataclass(frozen=True)
class StoredCredential:
    credential_id: str
    application_id: str
    key_sha256: str
    credential_active: bool
    application_active: bool
    expires_at: datetime | None

    def usable_at(self, now: datetime) -> bool:
        """Active key, active application, and not expired."""

        if not (self.credential_active and self.application_active):
            return False

        if self.expires_at is None:
            return True

        expires_at = self.expires_at
        if expires_at.tzinfo is None:
            # SQLite (unit tests) drops the time zone; values are UTC.
            expires_at = expires_at.replace(tzinfo=UTC)

        return now < expires_at


class CredentialStoreError(Exception):
    """Credential lookup failed; authentication must fail closed."""


class CredentialStore(Protocol):
    async def get(self, credential_id: str) -> StoredCredential | None: ...


def key_digest(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def generate_api_key(prefix: str = APPLICATION_KEY_PREFIX) -> IssuedKey:
    """Create a new key. The caller stores only ``key_sha256``."""

    credential_id = secrets.token_hex(8)
    api_key = f"{prefix}_{credential_id}_{secrets.token_urlsafe(32)}"

    return IssuedKey(
        credential_id=credential_id,
        api_key=api_key,
        key_sha256=key_digest(api_key),
    )


def parse_credential_id(
    api_key: str,
    pattern: re.Pattern[str] = KEY_PATTERN,
) -> str | None:
    """Return the credential ID if the key is well formed, else None."""

    match = pattern.fullmatch(api_key)
    return match.group(1) if match else None


class DatabaseCredentialStore:
    """Read credentials and their application from the governance database."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def get(self, credential_id: str) -> StoredCredential | None:
        query = (
            select(
                ApiCredential.credential_id,
                ApiCredential.application_id,
                ApiCredential.key_sha256,
                ApiCredential.is_active,
                Application.is_active,
                ApiCredential.expires_at,
            )
            .join(Application)
            .where(ApiCredential.credential_id == credential_id)
        )

        try:
            async with self._engine.connect() as connection:
                row = (await connection.execute(query)).one_or_none()
        except Exception as exc:
            raise CredentialStoreError("Credential lookup failed") from exc

        if row is None:
            return None

        return StoredCredential(*row)


def get_credential_store(request: Request) -> CredentialStore:
    """Use the engine created once per worker in the lifespan."""

    engine = getattr(request.app.state, "governance_async_engine", None)

    if engine is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gateway authentication unavailable.",
        )

    return DatabaseCredentialStore(engine)


def utc_now() -> datetime:
    return datetime.now(UTC)
