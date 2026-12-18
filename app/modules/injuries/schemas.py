from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.wellness_logs.schemas import LocalDate

Area = Literal[
    "head",
    "neck",
    "shoulder",
    "arm",
    "elbow",
    "wrist",
    "hand",
    "chest",
    "back",
    "abdomen",
    "hip",
    "thigh",
    "knee",
    "lower_leg",
    "ankle",
    "foot",
    "other",
]
Severity = Annotated[
    int,
    Field(strict=True, ge=0, le=10, description="Self-report, 0 no pain to 10 worst imaginable"),
]
Description = Annotated[str, Field(min_length=1, max_length=1000, pattern=r"^[^\x00]*$")]
Status = Literal["active", "monitoring", "improving", "closed"]
Action = Literal["check_in", "discuss_adjustment", "contact_professional"]


class Guidance(BaseModel):
    version: str = "injury-v1"
    retention_days: int | None = None
    support_key: str = "injury.contact_support"
    urgent_key: str = "injury.emergency_now"
    support: str = (
        "Tell a trusted coach or adult and contact a qualified healthcare professional. "
        "Closing a report does not clear you to return to play."
    )
    urgent: str = (
        "Get emergency help now for severe trouble breathing, or after a head impact "
        "with a seizure, repeated vomiting or a worsening headache that persists. "
        "In Sri Lanka call 1990. Elsewhere call local emergency services. "
        "Do not wait for a reply in LoadLens."
    )
    sources: list[str] = [
        "https://www.1990.lk/",
        "https://www.cdc.gov/heads-up/signs-symptoms/",
        "https://www.nhs.uk/symptoms/shortness-of-breath/",
    ]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Create(Input):
    consent_version: Literal["injury-v1"]
    team_id: UUID | None = None
    report_date: LocalDate | None = None
    body_area: Area
    pain_severity: Severity
    onset_date: LocalDate
    description: Description | None = None


class Edit(Input):
    body_area: Area | None = None
    pain_severity: Severity | None = None
    onset_date: LocalDate | None = None
    description: Description | None = None
    status: Status | None = None

    @model_validator(mode="after")
    def changes(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set - {"description"}
        ):
            raise ValueError("Provide changes")
        return self


class Share(Input):
    team_id: UUID
    consent_version: Literal["injury-v1"]


class FollowUp(Input):
    action: Action
    note: Annotated[str, Field(min_length=1, max_length=500, pattern=r"^[^\x00]*$")] | None = None


class Update(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    kind: Literal["created", "updated", "shared", "revoked", "closed", "acknowledged", "follow_up"]
    pain_severity: int | None
    action: Action | None
    note: str | None = None
    created_at: datetime


class Summary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    athlete_id: UUID
    team_id: UUID | None
    report_date: date
    onset_date: date
    body_area: Area
    pain_severity: Severity
    status: Status
    shared_at: datetime | None
    acknowledged: bool = False
    created_at: datetime
    updated_at: datetime
    expires_at: datetime


class Detail(Summary):
    description: str | None = None
    updates: list[Update]
    guidance: Guidance = Guidance()


class History(BaseModel):
    items: list[Summary]
    total: int
    offset: int
    limit: int
    guidance: Guidance = Guidance()


class Event(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    report_id: UUID
    kind: Literal["shared", "updated", "acknowledged", "follow_up"]
    created_at: datetime
