from typing import Annotated, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from app.api.dependencies.authorization import Role
from app.core.localization import Language as Language

Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    display_name: Name
    language: Language = "en"
    age_band: Literal["under_18", "18_plus"]
    apply_for_coaching: bool = False
    accepted_policy: Literal["v1"]

    @model_validator(mode="after")
    def adult_coach(self) -> Self:
        if self.apply_for_coaching and self.age_band == "under_18":
            raise ValueError("Only adults can apply")
        return self


class Changes(BaseModel):
    """Supply at least one non-null preference. Timezone must be an IANA name."""

    model_config = ConfigDict(extra="forbid", strict=True)
    display_name: Name | SkipJsonSchema[None] = None
    language: Language | SkipJsonSchema[None] = None
    timezone: str | SkipJsonSchema[None] = None

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value: str | None) -> str | None:
        if not value or len(value) > 64:
            raise ValueError("Expected IANA timezone")
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Expected IANA timezone") from None
        return value

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        if not self.model_fields_set or None in self.model_dump(exclude_unset=True).values():
            raise ValueError("Provide non-null changes")
        return self


class ProfileView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    display_name: str
    language: Language
    timezone: str
    role: Role
    status: Literal["active", "pending_coach", "pending_guardian"]
    minor: bool
