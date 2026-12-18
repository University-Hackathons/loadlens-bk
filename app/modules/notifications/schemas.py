from datetime import date, datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

Kind = Literal[
    "wellness_reminder",
    "training_reminder",
    "red_flag",
    "pain_report",
    "session_update",
    "weekly_summary",
]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class SettingsView(Input):
    enabled: bool = True
    push_enabled: bool = False
    muted: list[Kind] = []
    wellness_hour: int = 8


class SettingsPatch(Input):
    enabled: StrictBool | None = None
    push_enabled: StrictBool | None = None
    muted: list[Kind] | None = Field(None, max_length=6)
    wellness_hour: int | None = Field(None, strict=True, ge=0, le=23)

    @model_validator(mode="after")
    def changes(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("Supply one or more settings")
        if self.muted and len(set(self.muted)) != len(self.muted):
            raise ValueError("Duplicate category")
        return self


class DeviceInput(Input):
    token: str = Field(min_length=32, max_length=2048, pattern=r"^[A-Za-z0-9_:.-]+$", repr=False)


class Device(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    created_at: datetime
    current: bool = False


class Read(Input):
    read: StrictBool


class UnreadCount(BaseModel):
    unread_count: int


class Item(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    kind: Kind
    team_id: UUID | None
    plan_id: UUID | None
    local_day: date | None
    session_count: int | None
    created_at: datetime
    read_at: datetime | None


class Inbox(BaseModel):
    items: list[Item]
    unread_count: int
    has_more: bool
    total: int
    limit: int
    offset: int
