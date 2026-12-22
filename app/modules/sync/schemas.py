from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, RootModel, SkipValidation, model_validator

from app.modules.training_logs.schemas import CreateLog, EditLog, Instant
from app.modules.wellness_logs.schemas import CheckIn, LocalDate


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Mutation(Input):
    client_timestamp: Instant = Field(
        description="Client mutation time with offset, never used to order writes"
    )


class Existing(Mutation):
    record_id: UUID
    base_version: int = Field(strict=True, ge=1, le=2147483647)


class TrainingCreate(Mutation):
    kind: Literal["training"]
    operation: Literal["create"]
    data: CreateLog


class Changes(EditLog):
    idempotency_id: UUID

    @model_validator(mode="after")
    def has_patch(self) -> Self:
        if self.model_fields_set == {"idempotency_id"}:
            raise ValueError("Empty patch")
        return self


class TrainingUpdate(Existing):
    kind: Literal["training"]
    operation: Literal["update"]
    data: Changes


class DeleteKey(Input):
    idempotency_id: UUID


class TrainingDelete(Existing):
    kind: Literal["training"]
    operation: Literal["delete"]
    data: DeleteKey


class OfflineCheckIn(CheckIn):
    wellness_date: LocalDate = Field(description="Athlete-local date, today or earlier")


class WellnessCreate(Mutation):
    kind: Literal["wellness"]
    operation: Literal["create"]
    data: OfflineCheckIn


class WellnessUpdate(Existing):
    kind: Literal["wellness"]
    operation: Literal["update"]
    data: OfflineCheckIn


Record = TrainingCreate | TrainingUpdate | TrainingDelete | WellnessCreate | WellnessUpdate


class ParsedRecord(RootModel[Record]):
    pass


class Batch(Input):
    account_id: UUID = Field(description="Queue owner. Must match the verified athlete.")
    # Keep the full OpenAPI union but defer validation so one bad item cannot reject its peers.
    records: list[SkipValidation[Record]] = Field(min_length=1, max_length=50)


class Result(BaseModel):
    index: int
    idempotency_id: UUID | None = None
    status: Literal["success", "duplicate", "validation_failure", "conflict"]
    reason: (
        Literal[
            "invalid_record",
            "unavailable",
            "key_reused",
            "stale_version",
            "day_exists",
            "invalid_date",
            "invalid_plan",
        ]
        | None
    ) = None
    record_id: UUID | None = None
    version: int | None = None
    processed_at: datetime | None = None


class Response(BaseModel):
    server_timestamp: datetime
    results: list[Result]
