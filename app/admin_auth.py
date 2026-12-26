"""Administrator authentication, separate from application API keys.

Key format: ``aicpadm_<credential_id>_<secret>``, stored as a SHA-256 digest
in ``admin_credentials``. Application keys (``aicp_...``) are a different
credential type in a different table, so:

- an application key never authenticates on an admin route, and
- an administrator key never authenticates for inference.

Roles:

- ``auditor``: read-only admin routes.
- ``admin``: every admin route, including changes.
"""

import hmac
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal, Protocol

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.credentials import (
    key_digest,
    key_pattern,
    parse_credential_id,
    utc_now,
)
from app.governance_models import AdminCredential

logger = logging.getLogger(__name__)

ADMIN_KEY_PREFIX = "aicpadm"
ADMIN_KEY_PATTERN = key_pattern(ADMIN_KEY_PREFIX)

Role = Literal["admin", "auditor"]
ROLES: tuple[Role, ...] = ("admin", "auditor")

admin_bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="AdministratorKey",
)

_UNUSED_DIGEST = "0" * 64


@dataclass(frozen=True)
class AdminIdentity:
    credential_id: str
    name: str
    role: Role


@dataclass(frozen=True)
class StoredAdminCredential:
    credential_id: str
    name: str
    role: Role
    key_sha256: str
    is_active: bool
    expires_at: datetime | None

    def usable_at(self, now: datetime) -> bool:
        if not self.is_active:
            return False
        if self.expires_at is None:
            return True
        expires_at = self.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        return now < expires_at


class AdminCredentialStoreError(Exception):
    """Lookup failed; admin authentication must fail closed."""


class AdminCredentialStore(Protocol):
    async def get(self, credential_id: str) -> StoredAdminCredential | None: ...


def parse_admin_credential_id(api_key: str) -> str | None:
    return parse_credential_id(api_key, ADMIN_KEY_PATTERN)


class DatabaseAdminCredentialStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def get(self, credential_id: str) -> StoredAdminCredential | None:
        query = select(
            AdminCredential.credential_id,
            AdminCredential.name,
            AdminCredential.role,
            AdminCredential.key_sha256,
            AdminCredential.is_active,
            AdminCredential.expires_at,
        ).where(AdminCredential.credential_id == credential_id)

        try:
            async with self._engine.connect() as connection:
                row = (await connection.execute(query)).one_or_none()
        except Exception as exc:
            raise AdminCredentialStoreError("Admin credential lookup failed") from exc

        return None if row is None else StoredAdminCredential(*row)


def _engine(request: Request) -> AsyncEngine:
    engine = getattr(request.app.state, "governance_async_engine", None)
    if engine is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Administration unavailable.",
        )
    return engine


def get_admin_engine(request: Request) -> AsyncEngine:
    """The shared async engine, for admin routes that read or change data."""

    return _engine(request)


def get_admin_credential_store(request: Request) -> AdminCredentialStore:
    return DatabaseAdminCredentialStore(_engine(request))


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing administrator key.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def authenticate_admin(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(admin_bearer_scheme),
    ],
    store: Annotated[AdminCredentialStore, Depends(get_admin_credential_store)],
) -> AdminIdentity:
    """Any valid administrator key (either role)."""

    if credentials is None or not credentials.credentials:
        raise _unauthorized()

    api_key = credentials.credentials
    # An application key does not match this pattern: it is rejected here,
    # before any lookup, exactly like a malformed key.
    credential_id = parse_admin_credential_id(api_key)

    stored = None
    if credential_id is not None:
        try:
            stored = await store.get(credential_id)
        except AdminCredentialStoreError as exc:
            logger.warning("Administration unavailable: credential lookup failed")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Administration unavailable.",
            ) from exc

    expected = stored.key_sha256 if stored else _UNUSED_DIGEST
    matches = hmac.compare_digest(key_digest(api_key), expected)

    if stored is None or not matches or not stored.usable_at(utc_now()):
        raise _unauthorized()

    return AdminIdentity(
        credential_id=stored.credential_id,
        name=stored.name,
        role=stored.role,
    )


def require_role(*allowed: Role):
    """Dependency: an authenticated administrator with one of these roles."""

    async def dependency(
        identity: Annotated[AdminIdentity, Depends(authenticate_admin)],
    ) -> AdminIdentity:
        if identity.role not in allowed:
            logger.warning(
                "Admin %s (%s) refused: needs %s",
                identity.name,
                identity.role,
                "/".join(allowed),
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Administrator role not permitted for this action.",
            )
        return identity

    return dependency
