import re
from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, computed_field


def validate_date(value: object) -> object:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Expected YYYY-MM-DD")
    return value


LocalDate = Annotated[date, BeforeValidator(validate_date)]
Positive = Annotated[int, Field(strict=True, ge=1, le=5, description="1 worst, 5 best")]
Negative = Annotated[int, Field(strict=True, ge=1, le=5, description="1 least, 5 most severe")]


class Scores(BaseModel):
    sleep_quality: Positive
    muscle_soreness: Negative
    fatigue: Negative
    stress: Negative
    mood: Positive


class CheckIn(Scores):
    model_config = ConfigDict(extra="forbid")
    idempotency_id: UUID
    wellness_date: LocalDate = Field(description="Today in the athlete's profile timezone")
    notes: str | None = Field(default=None, max_length=1000, pattern=r"^[^\x00]*$")
    shared_team_id: UUID | None = Field(
        default=None,
        description="Explicitly share scores with this team's coach. Omit for private.",
    )


class Normalized(BaseModel):
    """v1. Each component ranges from 0 (worst) to 100 (best)."""

    sleep_quality: int
    muscle_soreness: int
    fatigue: int
    stress: int
    mood: int


class SharedLog(Scores):
    model_config = ConfigDict(from_attributes=True)
    athlete_id: UUID
    wellness_date: date
    shared_team_id: UUID | None

    @computed_field
    def normalized(self) -> Normalized:
        return normalize(self)


def normalize(scores: Scores) -> Normalized:
    return Normalized(
        sleep_quality=(scores.sleep_quality - 1) * 25,
        muscle_soreness=(5 - scores.muscle_soreness) * 25,
        fatigue=(5 - scores.fatigue) * 25,
        stress=(5 - scores.stress) * 25,
        mood=(scores.mood - 1) * 25,
    )


class PersonalLog(SharedLog):
    version: int
    id: UUID
    notes: str | None
    idempotency_id: UUID
    created_at: datetime
    updated_at: datetime


class Today(BaseModel):
    wellness_date: date
    record: PersonalLog | None


class History(BaseModel):
    items: list[PersonalLog | SharedLog]
    total: int
    limit: int
    offset: int
