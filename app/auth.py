"""API-key authentication for the AI Control Plane.

The caller's identity comes only from the database row of the presented
key, never from anything else in the request.
"""

import hmac
import logging
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.credentials import (
    CredentialStore,
    CredentialStoreError,
    get_credential_store,
    key_digest,
    parse_credential_id,
    utc_now,
)

logger = logging.getLogger(__name__)

bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="ApplicationAPIKey",
)

# Compared against when no credential is found, so unknown and known
# credential IDs take the same code path.
_UNUSED_DIGEST = "0" * 64


@dataclass(frozen=True)
class ApplicationIdentity:
    application_id: str


def _unauthorized() -> HTTPException:
    # One response for every failure: callers cannot tell a wrong secret
    # from a revoked, expired or unknown key.
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing API key.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_application(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
    store: Annotated[CredentialStore, Depends(get_credential_store)],
) -> ApplicationIdentity:
    """Validate a Bearer API key and return the identity stored for it."""

    if credentials is None or not credentials.credentials:
        raise _unauthorized()

    api_key = credentials.credentials
    credential_id = parse_credential_id(api_key)

    stored = None
    if credential_id is not None:
        try:
            stored = await store.get(credential_id)
        except CredentialStoreError as exc:
            logger.warning("Authentication unavailable: credential lookup failed")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Gateway authentication unavailable.",
            ) from exc

    expected_digest = stored.key_sha256 if stored else _UNUSED_DIGEST
    digest_matches = hmac.compare_digest(key_digest(api_key), expected_digest)

    if stored is None or not digest_matches:
        raise _unauthorized()

    if not stored.usable_at(utc_now()):
        # The credential ID is not secret and helps the operator.
        logger.info("Rejected inactive or expired credential %s", stored.credential_id)
        raise _unauthorized()

    return ApplicationIdentity(application_id=stored.application_id)
