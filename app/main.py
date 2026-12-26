import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import uuid4

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import text

from app.admin_api import router as admin_router
from app.auth import ApplicationIdentity, require_application
from app.evidence import (
    AsyncEvidenceWriter,
    EvidenceRecord,
    EvidenceStoreError,
    get_evidence_store,
)
from app.governance_db import (
    create_async_governance_engine,
    database_url_from_env,
)
from app.model_registry import MODEL_REGISTRY
from app.policy_audit import PolicyOutcome, log_policy_event
from app.policy_bundle import compute_revision
from app.policy_client import (
    OPA_POLICY_REVISION_PATH,
    PolicyClientError,
    PolicyRevisionMismatch,
    evaluate_model_access,
    get_expected_policy_revision,
    get_policy_client,
)
from app.provider_client import get_provider_client
from app.schemas import (
    ChatCompletionRequest,
    ChatCompletionResponse,
)
from app.settings import load_settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Validate configuration and own shared clients for this worker."""

    # Fail fast: invalid configuration stops startup instead of
    # surfacing later as HTTP 503 responses.
    settings = load_settings()

    # The gateway's own copy of the policy files (its route table reads
    # data.json) must be exactly the reviewed bundle OPA will serve.
    image_revision = compute_revision()
    if image_revision != settings.expected_policy_revision:
        raise RuntimeError(
            "Gateway policy files have revision "
            f"{image_revision}, but AICP_EXPECTED_POLICY_REVISION is "
            f"{settings.expected_policy_revision}. Rebuild the bundle "
            "(python3 -m app.policy_bundle build) and the image "
            "(docker compose up --build)."
        )

    # PostgreSQL is the only evidence store. Missing database
    # settings raise here and stop startup.
    engine = create_async_governance_engine(database_url_from_env())

    policy_client = httpx.AsyncClient(
        base_url=settings.opa_url,
        timeout=httpx.Timeout(settings.policy_timeout_seconds),
        follow_redirects=False,
        trust_env=False,
    )
    provider_client = httpx.AsyncClient(
        base_url=settings.provider_url,
        timeout=httpx.Timeout(settings.provider_timeout_seconds),
        follow_redirects=False,
        trust_env=False,
    )

    application.state.settings = settings
    application.state.governance_async_engine = engine
    application.state.policy_client = policy_client
    application.state.provider_client = provider_client

    try:
        yield
    finally:
        application.state.provider_client = None
        application.state.policy_client = None
        application.state.governance_async_engine = None

        await provider_client.aclose()
        await policy_client.aclose()

        await engine.dispose()


app = FastAPI(
    title="AI Control Plane",
    description=("Open-source AI governance and runtime security platform."),
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(admin_router)


@app.middleware("http")
async def add_request_id(request: Request, call_next):
    """Generate one trusted correlation ID per HTTP request."""

    request_id = str(uuid4())
    request.state.request_id = request_id

    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id

    return response


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str


@app.get(
    "/health/live",
    response_model=HealthResponse,
    tags=["Health"],
)
async def health_live() -> HealthResponse:
    """Check whether the API process is running."""
    return HealthResponse(
        status="ok",
        service="ai-control-plane",
        version=app.version,
    )


READINESS_TIMEOUT_SECONDS = 2.0


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, Literal["ok", "unavailable"]]


async def _database_ready(request: Request) -> bool:
    """Evidence can be written only if the migrated table is reachable."""

    engine = getattr(request.app.state, "governance_async_engine", None)

    if engine is None:
        return False

    async def probe() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1 FROM decisions LIMIT 1"))

    try:
        await asyncio.wait_for(probe(), READINESS_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("Readiness check failed: database")
        return False

    return True


async def _policy_ready(request: Request) -> bool:
    """OPA is ready only if it serves exactly the reviewed policy bundle."""

    client = getattr(request.app.state, "policy_client", None)
    settings = getattr(request.app.state, "settings", None)

    if client is None or settings is None:
        return False

    try:
        response = await client.get(
            OPA_POLICY_REVISION_PATH,
            timeout=READINESS_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        revision = response.json().get("result")
    except Exception:
        logger.warning("Readiness check failed: policy")
        return False

    if revision != settings.expected_policy_revision:
        logger.warning(
            "Readiness check failed: OPA serves policy revision %s, expected %s",
            revision,
            settings.expected_policy_revision,
        )
        return False

    return True


@app.get(
    "/health/ready",
    response_model=ReadinessResponse,
    tags=["Health"],
    responses={503: {"description": "A required dependency is unavailable"}},
)
async def health_ready(request: Request, response: Response) -> ReadinessResponse:
    """Check that evidence storage and policy evaluation are usable."""

    database_ok, policy_ok = await asyncio.gather(
        _database_ready(request),
        _policy_ready(request),
    )
    checks = {
        "database": "ok" if database_ok else "unavailable",
        "policy": "ok" if policy_ok else "unavailable",
    }
    ready = database_ok and policy_ok

    if not ready:
        response.status_code = 503

    return ReadinessResponse(
        status="ready" if ready else "not_ready",
        checks=checks,
    )


@app.post(
    "/v1/chat/completions",
    response_model=ChatCompletionResponse,
    tags=["AI Inference"],
    responses={
        502: {"description": "Invalid or failed model provider response"},
        504: {"description": "Model provider timed out"},
    },
)
async def create_chat_completion(
    request: ChatCompletionRequest,
    http_request: Request,
    identity: Annotated[
        ApplicationIdentity,
        Depends(require_application),
    ],
    client: Annotated[
        httpx.AsyncClient,
        Depends(get_provider_client),
    ],
    policy_client: Annotated[
        httpx.AsyncClient,
        Depends(get_policy_client),
    ],
    expected_revision: Annotated[
        str,
        Depends(get_expected_policy_revision),
    ],
    evidence_store: Annotated[
        AsyncEvidenceWriter,
        Depends(get_evidence_store),
    ],
) -> ChatCompletionResponse:
    """Authenticate, authorize, log, and forward inference."""

    request_id = http_request.state.request_id
    policy_version = "not_reported"
    policy_revision = "not_reported"

    async def record_decision(
        outcome: PolicyOutcome,
        reason: str,
    ) -> None:
        """Commit evidence before emitting its operational log."""

        record = EvidenceRecord(
            request_id=request_id,
            application_id=identity.application_id,
            model_id=request.model,
            outcome=outcome,
            reason=reason,
            policy_version=policy_version,
            policy_revision=policy_revision,
        )

        try:
            # Returns only after PostgreSQL confirms the commit.
            await evidence_store.write(record)
        except EvidenceStoreError as exc:
            raise HTTPException(
                status_code=503,
                detail="Governance evidence unavailable.",
            ) from exc

        log_policy_event(
            request_id=request_id,
            application_id=identity.application_id,
            model_id=request.model,
            outcome=outcome,
            reason=reason,
        )

    # Step 1: Evaluate authorization with OPA.
    try:
        decision = await evaluate_model_access(
            client=policy_client,
            application_id=identity.application_id,
            model_id=request.model,
            expected_revision=expected_revision,
        )

    except PolicyClientError as exc:
        if isinstance(exc, PolicyRevisionMismatch):
            # Record which policy actually answered, for the investigation.
            policy_revision = exc.served_revision
            logger.warning(
                "Refused decision from policy revision %s (expected %s)",
                exc.served_revision,
                expected_revision,
            )

        await record_decision(
            "error",
            "POLICY_EVALUATION_ERROR",
        )

        raise HTTPException(
            status_code=503,
            detail="Policy evaluation unavailable.",
        ) from exc
    # Version reported by the evaluated OPA decision.
    policy_version = decision.policy_version
    policy_revision = decision.policy_revision
    # Step 2: Reject explicit OPA denials.
    if not decision.allow:
        await record_decision(
            "deny",
            decision.reason,
        )
        if decision.reason == "MODEL_NOT_REGISTERED":
            raise HTTPException(
                status_code=404,
                detail="Model not found.",
            )

        raise HTTPException(
            status_code=403,
            detail="Application is not authorized for this model.",
        )

    # Step 3: Verify the approved provider route.
    registration = MODEL_REGISTRY.get(request.model)

    if registration is None or registration.provider_id != "mock-provider":
        await record_decision(
            "error",
            "ROUTE_UNAVAILABLE",
        )

        raise HTTPException(
            status_code=503,
            detail="Approved model route unavailable.",
        )

    # Step 4: Log the successful authorization.
    await record_decision(
        "allow",
        decision.reason,
    )

    # Step 5: Forward to the approved model provider.
    try:
        response = await client.post(
            "/v1/chat/completions",
            json=request.model_dump(),
        )

        response.raise_for_status()

        return ChatCompletionResponse.model_validate(response.json())

    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail="Model provider timed out.",
        ) from exc

    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail="Model provider unavailable.",
        ) from exc

    except (ValueError, ValidationError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Invalid model provider response.",
        ) from exc
