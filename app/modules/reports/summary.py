from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, computed_field

from app.modules.heat.schemas import HeatStatus
from app.modules.readiness.schemas import Status

Period = Literal["week", "range", "season"]


class Window(BaseModel):
    start: date
    until: date
    period: Period


class Rate(BaseModel):
    completed: int
    expected: int

    @computed_field  # type: ignore[prop-decorator]
    @property
    def percent(self) -> float | None:
        return round(100 * self.completed / self.expected, 2) if self.expected else None


class Compliance(BaseModel):
    sessions: Rate
    check_ins: Rate
    combined: Rate


class Member(BaseModel):
    athlete_id: UUID
    display_name: str
    compliance: Compliance


class Day(BaseModel):
    day: date
    sessions: int = 0
    total_load: int | None = None
    wellness_samples: int = 0
    mean_wellness: float | None = None
    readiness: dict[Status, int] = Field(default_factory=dict)


class Advisory(BaseModel):
    assessed_at: datetime
    venue_id: UUID
    recommendation: HeatStatus
    heat_index_c: float | None


class Coaching(BaseModel):
    acknowledgements: int
    reviews: int
    adjustments: int
    active_by_week: dict[date, bool]
    red_alerts_followed_by_adjustment: Rate


class Report(BaseModel):
    window: Window
    team_id: UUID | None
    athletes: int
    athlete_compliance: list[Member]
    sessions: int
    total_load: int | None
    compliance: Compliance
    mean_wellness: float | None
    readiness: dict[Status, int]
    rule_version: str
    rule_mode: str
    days: list[Day]
    coaching: Coaching | None
    heat_history: list[Advisory] | None
    reported_injury_events: int
    training_days_lost: None = None
    pilot_usability: None = None
    sus_score: None = None
    limitations: list[str]
