from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.accounts.schemas import Language
from app.modules.analytics.calculations import Metric
from app.modules.analytics.schemas import Quality
from app.modules.readiness.schemas import Assessment
from app.modules.training_logs.schemas import Activity, Effort, Minutes, PlannedOption


class ProfileSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    display_name: str
    role: Literal["athlete"]
    language: Language
    timezone: str


class CurrentMembership(BaseModel):
    team_id: UUID
    name: str
    sport: str
    institution: str
    status: Literal["active"]


class RecentTrainingLog(BaseModel):
    id: UUID
    team_id: UUID | None
    session_at: datetime
    activity: Activity
    duration_minutes: Minutes
    rpe: Effort
    session_load: int


class WellnessToday(BaseModel):
    wellness_date: date
    completed: bool


class AnalyticsSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    day: date
    calculation_version: str
    daily_load: Metric
    acute_ewma: Metric
    chronic_ewma: Metric
    acwr: Metric
    monotony: Metric
    strain: Metric
    wellness_score: Metric
    wellness_trend: Metric
    wellness_baseline_difference: Metric
    data_quality: Quality


class TrendPoint(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    day: date
    acute_ewma: Metric
    chronic_ewma: Metric
    wellness_score: Metric


class LoggingCompleteness(BaseModel):
    training: Metric
    wellness: Metric


class NotificationsUnavailable(BaseModel):
    status: Literal["unavailable"] = "unavailable"
    reason: Literal["not_implemented"] = "not_implemented"
    value: None = None


class AthleteDashboard(BaseModel):
    profile: ProfileSummary
    memberships: list[CurrentMembership]
    readiness: Assessment
    wellness_today: WellnessToday
    recent_training_logs: list[RecentTrainingLog]
    weekly_training_load: Metric = Field(
        description="Rolling seven-day total through today, provisional."
    )
    analytics: AnalyticsSummary
    trends: list[TrendPoint] = Field(description="Fourteen local dates through today.")
    logging_completeness: LoggingCompleteness = Field(
        description="Seven local dates through today, in percent."
    )
    upcoming_sessions: list[PlannedOption]
    unread_notification_count: NotificationsUnavailable
