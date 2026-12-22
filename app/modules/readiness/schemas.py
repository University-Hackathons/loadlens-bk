from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat

from app.modules.analytics.calculations import Metric

type Status = Literal["GREEN", "AMBER", "RED", "INSUFFICIENT_DATA"]


class ContextSignal(BaseModel):
    """An authorized upstream flag valid over [observed_at, expires_at)."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    active: bool
    observed_at: AwareDatetime
    expires_at: AwareDatetime


class Context(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    pain: ContextSignal | None = None
    heat: ContextSignal | None = None


class Completeness(BaseModel):
    training_days: int
    training_required: int = 28
    training_percent: FiniteFloat
    wellness_days: int
    wellness_required: int | None
    wellness_percent: FiniteFloat
    today_wellness: bool


class Metrics(BaseModel):
    acwr: Metric
    weekly_load: Metric
    previous_weekly_load: Metric
    workload_change_pct: Metric
    monotony: Metric
    strain: Metric
    wellness_score: Metric
    wellness_baseline: Metric
    wellness_drop: Metric
    active_pain: bool | None
    heat_flag: bool | None


class Explanation(BaseModel):
    """Health translations require native-speaker and domain review before production."""

    key: str
    parameters: dict[str, FiniteFloat | str | bool] = Field(default_factory=dict)


class Indicator(Explanation):
    indicator: str
    value: FiniteFloat | bool
    threshold: FiniteFloat | bool


class Assessment(BaseModel):
    athlete_id: UUID
    team_id: UUID | None
    day: date
    timezone: str
    status: Status
    assessed_at: AwareDatetime
    valid_until: AwareDatetime | None
    historical: bool
    rule_version: str
    rule_mode: Literal["demonstration", "reviewed", "unavailable"]
    calculation_version: str
    triggered_indicators: list[Indicator]
    metrics: Metrics
    explanation: Explanation
    suggested_actions: list[str]
    data_completeness: Completeness
    limitations: list[str]


class History(BaseModel):
    today: date
    items: list[Assessment]
