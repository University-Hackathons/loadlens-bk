from datetime import UTC, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)


def instant(value: object) -> object:
    if not isinstance(value, datetime) and not (isinstance(value, str) and "T" in value):
        raise ValueError("Use ISO 8601 with an offset")
    return value


def utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("Timestamp outside UTC range") from exc


def completed(value: datetime) -> datetime:
    if value > datetime.now(UTC):
        raise ValueError("Future session")
    return value


Instant = Annotated[AwareDatetime, BeforeValidator(instant), AfterValidator(utc)]
SessionTime = Annotated[Instant, AfterValidator(completed)]
Activity = Literal["practice", "strength", "conditioning", "competition", "recovery", "other"]
Minutes = Annotated[int, Field(strict=True, ge=1, le=720)]
Effort = Annotated[int, Field(strict=True, ge=0, le=10)]
Notes = Annotated[str, Field(max_length=1000, pattern=r"^[^\x00]*$")]


class CreateLog(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    idempotency_id: UUID
    team_id: UUID | None = None
    planned_session_id: UUID | None = None
    session_at: SessionTime
    activity: Activity
    duration_minutes: Minutes
    rpe: Effort
    notes: Notes | None = None


class EditLog(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    team_id: UUID | None = None
    planned_session_id: UUID | None = None
    session_at: SessionTime | None = None
    activity: Activity | None = None
    duration_minutes: Minutes | None = None
    rpe: Effort | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        required = {"session_at", "activity", "duration_minutes", "rpe"}
        if not self.model_fields_set or any(
            getattr(self, key) is None for key in required & self.model_fields_set
        ):
            raise ValueError("Missing session data")
        return self


class TeamLog(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    athlete_id: UUID
    team_id: UUID | None
    session_at: datetime
    activity: Activity
    duration_minutes: Minutes
    rpe: Effort
    session_load: int
    created_at: datetime
    updated_at: datetime


class PersonalLog(TeamLog):
    version: int
    planned_session_id: UUID | None
    notes: str | None
    idempotency_id: UUID


class History(BaseModel):
    items: list[PersonalLog | TeamLog]
    total: int
    offset: int
    limit: int


class PlannedOption(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    session_at: datetime
    team_id: UUID | None = None
    duration_minutes: Minutes | None = None
    expected_rpe: Effort | None = None
