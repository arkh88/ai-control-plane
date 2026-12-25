"""Gateway route table, loaded from the shared policy data file.

`policies/data.json` is the single source of truth for registered models,
their provider routes and application access. OPA loads the same file as
policy data and makes every access decision. The gateway reads it only to
know where an approved model is routed, so the two cannot drift apart.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

POLICY_DATA_PATH = Path(__file__).resolve().parents[1] / "policies" / "data.json"

ModelId = str


class _ModelEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Only providers the gateway can actually route to.
    provider: Literal["mock-provider"]


class _ApplicationEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    models: list[ModelId]


class ModelAccessData(BaseModel):
    """Schema of data.aicp.model_access in policies/data.json."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    models: dict[ModelId, _ModelEntry]
    applications: dict[str, _ApplicationEntry]

    @model_validator(mode="after")
    def applications_use_registered_models(self) -> "ModelAccessData":
        for app_id, app in self.applications.items():
            unknown = sorted(set(app.models) - set(self.models))

            if unknown:
                raise ValueError(
                    f"Application {app_id!r} references unregistered models: "
                    + ", ".join(unknown)
                )

        return self


@dataclass(frozen=True, slots=True)
class ModelRegistration:
    model_id: str
    provider_id: str


def load_model_access_data(path: Path = POLICY_DATA_PATH) -> ModelAccessData:
    """Read and validate the policy data, or fail loudly at import time."""

    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        return ModelAccessData.model_validate(document["aicp"]["model_access"])
    except (OSError, ValueError, KeyError, TypeError, ValidationError) as exc:
        raise RuntimeError(f"Invalid policy data file: {path}") from exc


MODEL_ACCESS_DATA = load_model_access_data()

# Trusted server-side route table. Clients cannot supply provider destinations.
MODEL_REGISTRY: Mapping[str, ModelRegistration] = MappingProxyType(
    {
        model_id: ModelRegistration(model_id=model_id, provider_id=entry.provider)
        for model_id, entry in MODEL_ACCESS_DATA.models.items()
    }
)
