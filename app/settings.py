"""Typed gateway configuration, validated once at startup."""

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Trusted deployment configuration read from environment variables.

    API keys are not configuration: they live in the database (P8).
    """

    model_config = SettingsConfigDict(extra="ignore", frozen=True)

    # Content digest of the reviewed policy bundle (python3 -m app.policy_bundle).
    # OPA must report exactly this revision, at readiness and in every decision.
    expected_policy_revision: str = Field(
        validation_alias="AICP_EXPECTED_POLICY_REVISION",
        pattern=r"^sha256:[0-9a-f]{64}$",
    )
    opa_url: str = Field(
        default="http://opa:8181",
        validation_alias="OPA_URL",
        pattern=r"^https?://",
    )
    provider_url: str = Field(
        default="http://mock-provider:8001",
        validation_alias="MOCK_PROVIDER_URL",
        pattern=r"^https?://",
    )
    policy_timeout_seconds: float = Field(
        default=2.0,
        validation_alias="AICP_POLICY_TIMEOUT_SECONDS",
        gt=0,
        le=30,
    )
    provider_timeout_seconds: float = Field(
        default=5.0,
        validation_alias="AICP_PROVIDER_TIMEOUT_SECONDS",
        gt=0,
        le=120,
    )


def load_settings() -> Settings:
    """Load settings or fail with variable names only, never their values."""

    try:
        return Settings()
    except ValidationError as exc:
        invalid = sorted({str(error["loc"][0]) for error in exc.errors()})
        raise RuntimeError(
            "Invalid gateway configuration: " + ", ".join(invalid)
        ) from None
