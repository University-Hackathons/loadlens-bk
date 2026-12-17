"""Server-only, venue-specific reviewed policy. No default exercise cutoffs."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, model_validator

Reference = Annotated[str, Field(min_length=1, max_length=240)]


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)
    start: AwareDatetime
    end: AwareDatetime
    source: Reference

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start >= self.end:
            raise ValueError("End must follow start")
        return self

    def covers(self, at: datetime) -> bool:
        return self.start <= at < self.end


class ReviewedPolicy(Window):
    version: Reference
    reviewer: Reference
    approval: Reference
    school_directive: Reference
    caution_c: FiniteFloat | None = None
    stop_c: FiniteFloat | None = None
    allow_go: bool = False
    include_nata_breaks: bool = False
    closures: tuple[Window, ...] = ()

    @model_validator(mode="after")
    def thresholds(self) -> Self:
        if self.caution_c is None and self.stop_c is None and not self.allow_go:
            return self
        if self.caution_c is None or self.stop_c is None or self.caution_c >= self.stop_c:
            raise ValueError("Provide ordered, jointly reviewed heat-index thresholds")
        return self


type Policies = dict[UUID, ReviewedPolicy]
