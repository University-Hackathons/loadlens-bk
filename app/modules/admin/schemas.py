from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies.authorization import Role
from app.modules.teams.schemas import Label

Limit = Annotated[int, Field(strict=True, ge=1, le=10000000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Account(Input):
    action: Literal[
        "approve",
        "reject",
        "suspend",
        "reactivate",
        "review_deletion",
        "archive_team",
        "archive_institution",
    ]
    target: UUID


class Guardian(Input):
    action: Literal["guardian"]
    target: UUID
    evidence: UUID


class Create(Input):
    action: Literal["create_institution"]
    name: Label


class Rename(Input):
    action: Literal["rename_institution"]
    target: UUID
    name: Label


class Assign(Input):
    action: Literal["assign"]
    target: UUID
    institution_id: UUID | None


class Capacity(Input):
    action: Literal["team_limit"]
    target: UUID
    athlete_limit: Limit


class Limits(Input):
    action: Literal["limits"]
    accounts: Limit | None
    teams_per_coach: Limit | None


Command = Annotated[
    Account | Guardian | Create | Rename | Assign | Capacity | Limits, Field(discriminator="action")
]


class Stats(BaseModel):
    accounts: int | None
    teams_per_coach: int | None
    users: int
    active_accounts: int
    pending_coaches: int
    deletion_requests: int
    teams: int
    sessions_7d: int
    logging_athletes_7d: int


class User(BaseModel):
    id: UUID
    display_name: str
    role: Role
    status: Literal["active", "disabled", "pending_coach", "pending_guardian"]
    consents: list[str]
    deletion_requested_at: datetime | None
    reviewed_at: datetime | None


class Team(BaseModel):
    id: UUID
    owner_id: UUID
    owner_name: str
    name: str
    athlete_limit: int
    members: int
    archived_at: datetime | None
    institution_id: UUID | None
    institution_name: str | None


class Institution(BaseModel):
    id: UUID
    name: str
    archived: bool


class Event(BaseModel):
    id: UUID
    actor_id: UUID | None
    target_id: UUID | None
    action: str
    recorded_at: datetime
