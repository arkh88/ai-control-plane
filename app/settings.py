"""Typed gateway configuration, validated once at startup."""

from typing import Literal

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Trusted deployment configuration read from environment variables."""

    model_config = SettingsConfigDict(extra="ignore", frozen=True)

    api_key_sha256: str = Field(
        validation_alias="AICP_API_KEY_SHA256",
        pattern=r"^[0-9a-f]{64}$",
    )
    app_id: str = Field(
        default="demo-app",
        validation_alias="AICP_APP_ID",
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$",
    )
    evidence_backend: Literal["postgres", "sqlite"] = Field(
        validation_alias="AICP_EVIDENCE_BACKEND",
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
