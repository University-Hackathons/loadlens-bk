from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, field_validator


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    team_id: UUID
    venue_id: UUID
    session_at: AwareDatetime

    @field_validator("session_at")
    @classmethod
    def supported_date(cls, value: datetime) -> datetime:
        if value.year in (1, 9999):
            raise ValueError("Date outside supported timezone conversion range")
        return value


class Hour(BaseModel):
    model_config = ConfigDict(frozen=True)
    time: AwareDatetime
    temperature_c: FiniteFloat | None
    relative_humidity_percent: FiniteFloat | None = Field(ge=0, le=100)
    shortwave_radiation_w_m2: FiniteFloat | None = Field(ge=0)
    wind_speed_m_s: FiniteFloat | None = Field(ge=0)


class Forecast(Plan):
    timezone: str
    provider: Literal["Open-Meteo"] = "Open-Meteo"
    fetched_at: AwareDatetime | None
    expires_at: AwareDatetime | None
    age_seconds: int | None
    lead_seconds: int
    retry_at: AwareDatetime | None
    freshness: Literal["fresh", "stale", "unavailable"]
    issue: str | None
    selected: Hour | None
    missing_fields: list[str]
    uncertainty: list[str] = [
        "heat.model_issue_time_unknown",
        "heat.grid_forecast_only",
        "heat.hourly_resolution",
        "heat.uncertainty_increases_with_lead",
        "heat.verify_on_site",
        "heat.official_restrictions_take_precedence",
    ]


class ForecastSeries(Forecast):
    hourly: list[Hour]


HeatStatus = Literal["GO", "CAUTION", "STOP", "UNKNOWN"]


class Assessment(BaseModel):
    id: UUID
    assessed_at: AwareDatetime
    forecast: Forecast
    method: Literal["nws_heat_index_v1"] = "nws_heat_index_v1"
    heat_index_c: FiniteFloat | None
    recommendation: HeatStatus
    reason: str
    rule_version: str | None
    source: str | None
    school_directive: str | None
    caution_c: FiniteFloat | None = None
    stop_c: FiniteFloat | None = None
    guidance: list[str]
    limitations: list[str] = [
        "heat.shade_light_wind",
        "heat.not_wbgt",
        "heat.exertion_not_modeled",
        "heat.start_time_only",
        "heat.no_safety_clearance",
    ]


class ComparisonSlot(BaseModel):
    time: AwareDatetime
    heat_index_c: FiniteFloat | None
    recommendation: HeatStatus
    reason: str


class Preview(BaseModel):
    assessment: Assessment
    hourly: list[Hour]
    alternatives: list[ComparisonSlot]


class History(BaseModel):
    historical: Literal[True] = True
    items: list[Assessment]
    limit: int
    offset: int
