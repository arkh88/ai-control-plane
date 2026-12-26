"""Typed, fail-closed HTTP client for Open Policy Agent."""

from typing import Literal

import httpx
from fastapi import HTTPException, Request
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    model_validator,
)

OPA_DECISION_PATH = "/v1/data/aicp/authz/decision"
OPA_POLICY_VERSION_PATH = "/v1/data/aicp/authz/policy_version"
OPA_POLICY_REVISION_PATH = "/v1/data/aicp/authz/policy_revision"

DecisionReason = Literal[
    "ALLOW",
    "MODEL_NOT_ALLOWED",
    "UNKNOWN_APPLICATION",
    "MODEL_NOT_REGISTERED",
]


class PolicyClientError(Exception):
    """Policy evaluation could not produce a trusted decision."""


class PolicyRevisionMismatch(PolicyClientError):
    """OPA decided with a policy other than the reviewed bundle."""

    def __init__(self, served_revision: str) -> None:
        super().__init__("OPA served an unexpected policy revision.")
        # Kept for the error evidence record: which policy actually answered.
        self.served_revision = served_revision


class PolicyDecision(BaseModel):
    """Strict authorization decision returned by OPA."""

    model_config = ConfigDict(extra="forbid")

    allow: StrictBool
    reason: DecisionReason
    # Both required (P11): a decision without them is not trusted.
    policy_version: Literal["model-access/v1"]
    policy_revision: str = Field(pattern=r"^(sha256:[0-9a-f]{64}|unbundled)$")

    @model_validator(mode="after")
    def validate_consistency(self):
        if self.allow and self.reason != "ALLOW":
            raise ValueError("Allowed decision has an invalid reason.")

        if not self.allow and self.reason == "ALLOW":
            raise ValueError("Denied decision has an invalid reason.")

        return self


class OPAResponse(BaseModel):
    """OPA Data API response envelope."""

    result: PolicyDecision


def get_policy_client(request: Request) -> httpx.AsyncClient:
    """Return the shared OPA client created at application startup."""

    client = getattr(request.app.state, "policy_client", None)

    if client is None:
        raise HTTPException(
            status_code=503,
            detail="Policy evaluation unavailable.",
        )

    return client


def get_expected_policy_revision(request: Request) -> str:
    """The reviewed bundle revision from startup configuration."""

    settings = getattr(request.app.state, "settings", None)

    if settings is None:
        raise HTTPException(
            status_code=503,
            detail="Policy evaluation unavailable.",
        )

    return settings.expected_policy_revision


async def evaluate_model_access(
    client: httpx.AsyncClient,
    application_id: str,
    model_id: str,
    expected_revision: str,
) -> PolicyDecision:
    """Evaluate access; never invent an allow decision.

    Raises PolicyRevisionMismatch if OPA answered with any policy other
    than ``expected_revision``: the decision is then not trusted.
    """

    try:
        response = await client.post(
            OPA_DECISION_PATH,
            json={
                "input": {
                    "application_id": application_id,
                    "model_id": model_id,
                }
            },
        )

        response.raise_for_status()

        parsed = OPAResponse.model_validate(response.json())

    except httpx.TimeoutException as exc:
        raise PolicyClientError("OPA policy evaluation timed out.") from exc

    except httpx.HTTPError as exc:
        raise PolicyClientError("OPA policy service unavailable.") from exc

    except (ValueError, ValidationError) as exc:
        raise PolicyClientError("OPA returned an invalid policy decision.") from exc

    decision = parsed.result

    if decision.policy_revision != expected_revision:
        raise PolicyRevisionMismatch(decision.policy_revision)

    return decision
