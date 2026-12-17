from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.modules.analytics.calculations import VERSION, Metric
from app.modules.wellness_logs.schemas import LocalDate, Normalized


class RestConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: LocalDate
    shared_team_id: UUID | None = None


class Quality(BaseModel):
    training_state: Literal["training", "rest", "missing"]
    session_count: int
    consecutive_training_days: int
    missing_training_days_7d: int
    missing_wellness_days_7d: int
    provisional: bool


class DailyAnalytics(BaseModel):
    athlete_id: UUID
    team_id: UUID | None
    day: date
    timezone: str
    calculation_version: str = VERSION
    daily_load: Metric
    weekly_load: Metric
    acute_ewma: Metric
    chronic_ewma: Metric
    acwr: Metric
    monotony: Metric
    strain: Metric
    wellness: Normalized | None
    wellness_score: Metric
    wellness_mean_7d: Metric
    wellness_trend: Metric
    wellness_baseline_difference: Metric
    training_completeness: Metric
    wellness_completeness: Metric
    data_quality: Quality


class History(BaseModel):
    today: date
    items: list[DailyAnalytics]
