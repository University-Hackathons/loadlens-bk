from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]
Description = Annotated[str, StringConstraints(max_length=2000, pattern=r"^[^\x00]*$")]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TeamCreate(Input):
    name: Label
    sport: Label
    institution: Label
    description: Description = ""


class Patch(Input):
    @model_validator(mode="after")
    def nonempty(self) -> Self:
        if not self.model_fields_set or None in self.model_dump(exclude_unset=True).values():
            raise ValueError("Provide at least one non-null field")
        return self


class TeamPatch(Patch):
    name: Label | SkipJsonSchema[None] = None
    sport: Label | SkipJsonSchema[None] = None
    institution: Label | SkipJsonSchema[None] = None
    description: Description | SkipJsonSchema[None] = None


class TeamView(TeamCreate):
    id: UUID
    owner_id: UUID
    athlete_limit: int
    archived_at: datetime | None


class TeamDetail(TeamView):
    coach_name: str | None


class VenueCreate(Input):
    name: Label
    latitude: Latitude
    longitude: Longitude
    timezone: str = "Asia/Colombo"

    @field_validator("timezone")
    @classmethod
    def timezone_name(cls, value: str) -> str:
        try:
            if len(value) > 64:
                raise ValueError
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Expected IANA timezone") from None
        return value


class VenuePatch(Patch):
    name: Label | SkipJsonSchema[None] = None
    latitude: Latitude | SkipJsonSchema[None] = None
    longitude: Longitude | SkipJsonSchema[None] = None
    timezone: str | SkipJsonSchema[None] = None

    @field_validator("timezone")
    @classmethod
    def timezone_name(cls, value: str) -> str:
        return VenueCreate.timezone_name(value)


class VenueView(VenueCreate):
    id: UUID
    team_id: UUID


class MemberView(BaseModel):
    athlete_id: UUID
    display_name: str
    status: Literal["active", "left", "removed", "archived"]
    updated_at: datetime


class InvitationCreate(Input):
    replace_active: bool = False
    expires_in_hours: int = Field(default=72, ge=1, le=720)


class InvitationView(BaseModel):
    id: UUID
    team_id: UUID
    expires_at: datetime
    revoked_at: datetime | None


class InvitationSecret(InvitationView):
    code: str
    link: str


class Join(Input):
    code: str | None = Field(default=None, min_length=1, max_length=128)
    link: str | None = Field(default=None, min_length=1, max_length=2048)

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if (self.code is None) == (self.link is None):
            raise ValueError("Provide either code or link")
        return self
