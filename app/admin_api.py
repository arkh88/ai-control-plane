"""Administrator HTTP API (``/admin/v1``).

Every route needs an administrator key (``aicpadm_...``). Application keys
get 401 here. Read routes accept the ``auditor`` and ``admin`` roles;
routes that change data need ``admin``. Every change is logged with the
administrator's name and credential ID.

The routes reuse the operator command functions in ``app.cli`` through
``run_sync``, so the HTTP API and the CLI cannot drift apart.
"""

import logging
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine

from app.admin_auth import (
    AdminIdentity,
    authenticate_admin,
    get_admin_engine,
    require_role,
)
from app.cli import CommandError, list_keys, revoke_key

logger = logging.getLogger(__name__)

CREDENTIAL_ID = r"^[0-9a-f]{16}$"
APPLICATION_ID = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"

router = APIRouter(
    prefix="/admin/v1",
    tags=["Admin"],
    responses={
        401: {"description": "Missing or invalid administrator key"},
        403: {"description": "Administrator role not permitted"},
        503: {"description": "Administration unavailable"},
    },
)

Reader = Annotated[AdminIdentity, Depends(require_role("auditor", "admin"))]
Writer = Annotated[AdminIdentity, Depends(require_role("admin"))]
Engine = Annotated[AsyncEngine, Depends(get_admin_engine)]


class WhoAmIResponse(BaseModel):
    credential_id: str
    name: str
    role: str


class CredentialResponse(BaseModel):
    credential_id: str
    application_id: str
    status: str
    created_at: datetime
    expires_at: datetime | None


class RevokeResponse(BaseModel):
    credential_id: str
    revoked: bool
    already_revoked: bool


def _unavailable(exc: Exception) -> HTTPException:
    logger.warning("Administration unavailable: database error")
    return HTTPException(status_code=503, detail="Administration unavailable.")


@router.get("/whoami", response_model=WhoAmIResponse)
async def whoami(
    identity: Annotated[AdminIdentity, Depends(authenticate_admin)],
) -> WhoAmIResponse:
    """Which administrator key is this, and which role does it have?"""

    return WhoAmIResponse(
        credential_id=identity.credential_id,
        name=identity.name,
        role=identity.role,
    )


@router.get("/credentials", response_model=list[CredentialResponse])
async def list_credentials(
    identity: Reader,
    engine: Engine,
    application: Annotated[str | None, Query(pattern=APPLICATION_ID)] = None,
) -> list[CredentialResponse]:
    """Application keys and their status. Never secrets or digests."""

    try:
        async with engine.connect() as connection:
            keys = await connection.run_sync(
                lambda sync: list_keys(sync, application_id=application)
            )
    except Exception as exc:
        raise _unavailable(exc) from exc

    return [
        CredentialResponse(
            credential_id=key.credential_id,
            application_id=key.application_id,
            status=key.status,
            created_at=key.created_at,
            expires_at=key.expires_at,
        )
        for key in keys
    ]


@router.post(
    "/credentials/{credential_id}/revoke",
    response_model=RevokeResponse,
    responses={404: {"description": "Credential not found"}},
)
async def revoke_credential(
    identity: Writer,
    engine: Engine,
    credential_id: Annotated[str, Path(pattern=CREDENTIAL_ID)],
) -> RevokeResponse:
    """Revoke an application key. It returns 401 from the next request."""

    try:
        async with engine.begin() as connection:
            revoked = await connection.run_sync(
                lambda sync: revoke_key(sync, credential_id)
            )
    except CommandError as exc:
        raise HTTPException(status_code=404, detail="Credential not found.") from exc
    except Exception as exc:
        raise _unavailable(exc) from exc

    logger.info(
        "Admin %s (credential %s) revoked application credential %s%s",
        identity.name,
        identity.credential_id,
        credential_id,
        "" if revoked else " (already revoked)",
    )
    return RevokeResponse(
        credential_id=credential_id,
        revoked=True,
        already_revoked=not revoked,
    )
