"""Rule provenance is selected by the server, never by an assessment request."""

from hashlib import sha256
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Thresholds(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False, strict=True)
    acwr: float = Field(gt=0)
    workload_change_pct: float = Field(gt=0)
    monotony: float = Field(gt=0)
    strain: float = Field(gt=0)
    wellness_drop: float = Field(gt=0, le=100)
    min_baseline_days: int = Field(ge=1, le=7)
    ttl_minutes: int = Field(ge=1, le=1440)


class Review(BaseModel):
    """Required sign-off record for a future code-reviewed release."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, str_strip_whitespace=True, str_min_length=1
    )
    reviewer: str
    evidence_reference: str
    population: str
    approval_reference: str


class RuleSet(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    version: str
    mode: Literal["demonstration", "reviewed", "unavailable"]
    thresholds: Thresholds | None
    review: Review | None = None

    @model_validator(mode="after")
    def validate_release(self) -> Self:
        if (self.mode == "reviewed") != (self.review is not None):
            raise ValueError("Reviewed release requires an approval record")
        if (self.mode == "unavailable") != (self.thresholds is None):
            raise ValueError("Active rules require thresholds")
        if not self.version.startswith(
            {"reviewed": "reviewed-", "demonstration": "demo-", "unavailable": "unavailable-"}[
                self.mode
            ]
        ):
            raise ValueError("Rule version must identify the release type")
        return self


def demonstration(thresholds: Thresholds) -> RuleSet:
    suffix = sha256(thresholds.model_dump_json().encode()).hexdigest()[:16]
    return RuleSet(version=f"demo-v1-{suffix}", mode="demonstration", thresholds=thresholds)
