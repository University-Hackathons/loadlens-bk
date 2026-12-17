from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.modules.analytics.calculations import Metric
from app.modules.analytics.schemas import DailyAnalytics
from app.modules.readiness.schemas import Assessment, Status
from app.modules.wellness_logs.schemas import LocalDate, Scores


class Team(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str


class Compliance(BaseModel):
    training_percent: float
    wellness_percent: float
    check_in: Literal["shared", "missing_or_private"]
    training: Literal["training", "rest", "missing_or_private"]
    missing_training_days_28d: int


class Athlete(BaseModel):
    athlete_id: UUID
    display_name: str
    readiness: Assessment
    compliance: Compliance
    flag_id: str | None
    reviewed: bool = False
    acknowledged: bool = False


class FlagInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    flag_id: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    day: LocalDate


class CoachingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["adjustment", "follow_up"]
    note: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]*$"
        ),
    ]
    follow_up_date: LocalDate | None = None


class CoachingRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    kind: Literal["adjustment", "follow_up", "review", "acknowledge"]
    note: str | None
    flag_id: str | None
    day: date | None
    follow_up_date: date | None
    recorded_at: datetime


class Trend(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    day: date
    daily_load: Metric
    acute_ewma: Metric
    chronic_ewma: Metric
    wellness_score: Metric


class Counts(BaseModel):
    team: Team
    squad_size: int
    total: int
    unacknowledged_flags: int
    counts: dict[Status, int]
    missing_or_private_check_ins: int
    missing_or_private_training: int
    training_percent: float | None
    wellness_percent: float | None


class Squad(Counts):
    limit: int
    offset: int
    items: list[Athlete]


class ComplianceItem(Compliance):
    athlete_id: UUID
    name: str
    day: date
    status: Status


class CompliancePage(BaseModel):
    total: int
    offset: int
    limit: int
    items: list[ComplianceItem]


class Review(BaseModel):
    team: Team
    athlete: Athlete
    actions: list[CoachingRecord]
    trends: list[Trend]
    analytics: DailyAnalytics
    wellness: Scores | None
