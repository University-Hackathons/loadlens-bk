from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.analytics.schemas import DailyAnalytics
from app.modules.coach_risk.schemas import CoachingInput, CoachingRecord
from app.modules.heat.schemas import Assessment as Heat
from app.modules.readiness.schemas import Assessment
from app.modules.training_logs.schemas import Activity, Effort, Instant, Minutes

Status = Literal["draft", "scheduled", "completed", "cancelled"]
Title = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[^\x00-\x1f\x7f]+$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Assignment(Input):
    athlete_id: UUID
    duration_minutes: Minutes | None = None
    expected_rpe: Effort | None = None


class Proposal(Input):
    team_id: UUID
    venue_id: UUID
    title: Title
    activity: Activity
    session_at: Instant
    duration_minutes: Minutes
    expected_rpe: Effort
    assignments: list[Assignment] = Field(default_factory=list, max_length=10000)

    @field_validator("assignments")
    @classmethod
    def distinct(cls, items: list[Assignment]) -> list[Assignment]:
        if len({a.athlete_id for a in items}) != len(items):
            raise ValueError("Duplicate assignment")
        return items

    @field_validator("session_at")
    @classmethod
    def valid_year(cls, value: datetime) -> datetime:
        if not 1 < value.year < 9999:
            raise ValueError("Unsupported date")
        return value


class Create(Proposal):
    status: Literal["draft", "scheduled"] = "draft"

    @model_validator(mode="after")
    def assigned(self) -> Self:
        if self.status == "scheduled" and not self.assignments:
            raise ValueError("Scheduling requires assignments")
        return self


class Edit(Input):
    venue_id: UUID | None = None
    title: Title | None = None
    activity: Activity | None = None
    session_at: Instant | None = None
    duration_minutes: Minutes | None = None
    expected_rpe: Effort | None = None
    assignments: list[Assignment] | None = Field(default=None, max_length=10000)
    status: Status | None = None

    @model_validator(mode="after")
    def changes(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("Provide changes without null fields")
        if self.status in ("cancelled", "completed") and len(self.model_fields_set) > 1:
            raise ValueError("Terminal transitions must be submitted separately")
        return self


class Assigned(Assignment):
    effective_duration_minutes: int
    effective_rpe: int
    estimated_load: int


class SessionView(BaseModel):
    id: UUID
    team_id: UUID
    venue_id: UUID | None
    timezone: str
    title: str
    activity: Activity
    session_at: datetime
    duration_minutes: int
    expected_rpe: int
    estimated_load: int
    status: Status
    assignments: list[Assigned]


class Calendar(BaseModel):
    start: date
    until: date
    items: list[SessionView]


class Scenario(Proposal):
    replaces_id: UUID | None = None


class Projection(BaseModel):
    assignment: Assigned
    current: DailyAnalytics
    projected: DailyAnalytics
    readiness: Assessment
    other_scheduled_load: int
    rest_conflict: bool


class Preview(BaseModel):
    estimated_load: int
    heat: Heat
    athletes: list[Projection]
    hypothetical: Literal[True] = True


class Adjustment(CoachingInput):
    athlete_id: UUID
    kind: Literal["adjustment"] = "adjustment"


class AdjustmentView(CoachingRecord):
    athlete_id: UUID
    planned_session_id: UUID
