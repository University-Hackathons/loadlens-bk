from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies.authorization import RequestSession
from app.api.v1.teams import Coach, Participant
from app.core.errors import ErrorResponse
from app.integrations.open_meteo import OpenMeteo, Weather
from app.modules.accounts.models import Profile
from app.modules.heat import schemas as dto
from app.modules.heat.engine import assess
from app.modules.heat.models import HeatAssessment
from app.modules.heat.service import select_hour
from app.modules.teams.models import Venue
from app.modules.teams.service import visible_teams

router = APIRouter(
    prefix="/heat",
    tags=["Venue heat advisor"],
    responses={
        code: {"model": ErrorResponse, "description": message}
        for code, message in {
            401: "Authentication required",
            403: "Account or role not permitted",
            404: "Venue or team unavailable",
            409: "Venue changed, please retry",
            422: "Invalid session or filters",
        }.items()
    },
)


def provider(request: Request) -> OpenMeteo:
    weather: OpenMeteo = request.app.state.weather
    return weather


WeatherProvider = Annotated[OpenMeteo, Depends(provider)]


def lookup(session: Session, actor: Profile, team_id: UUID, venue_id: UUID) -> Venue:
    team = visible_teams(actor).subquery()
    venue = session.scalar(
        select(Venue)
        .join(team, Venue.team_id == team.c.id)
        .where(Venue.team_id == team_id, Venue.id == venue_id)
        .execution_options(populate_existing=True)
    )
    if not venue:
        raise HTTPException(404)
    return venue


def retrieve(
    session: Session, actor: Profile, plan: dto.Plan, weather: OpenMeteo
) -> tuple[dto.ForecastSeries, Weather]:
    venue = lookup(session, actor, plan.team_id, plan.venue_id)
    location = (venue.latitude, venue.longitude, venue.timezone)
    data = weather.get(venue.latitude, venue.longitude)
    # Membership or venue configuration could have changed during the network request.
    venue = lookup(session, actor, plan.team_id, plan.venue_id)
    if location != (venue.latitude, venue.longitude, venue.timezone):
        raise HTTPException(409)
    selected = select_hour(plan, venue.timezone, data, datetime.now(UTC))
    return dto.ForecastSeries(**selected.model_dump(), hourly=list(data.hours)), data


@router.get("/forecast")
def forecast(
    plan: Annotated[dto.Plan, Query()],
    actor: Participant,
    session: RequestSession,
    weather: WeatherProvider,
) -> dto.ForecastSeries:
    """Hourly UTC forecast and the hour containing the offset-aware planned start."""
    series, _ = retrieve(session, actor, plan, weather)
    return series


@router.get("/assessment")
def preview(
    plan: Annotated[dto.Plan, Query()],
    coach: Coach,
    session: RequestSession,
    weather: WeatherProvider,
    request: Request,
) -> dto.Preview:
    """Evaluate a session and each upcoming hour on its venue-local date without recording it."""
    series, data = retrieve(session, coach, plan, weather)
    selected = dto.Forecast.model_validate(series.model_dump(exclude={"hourly"}))
    policy = request.app.state.settings.heat_policies.get(plan.venue_id)
    now = datetime.now(UTC)
    zone = ZoneInfo(series.timezone)
    day = plan.session_at.astimezone(zone).date()
    hours = [hour for hour in series.hourly if hour.time.astimezone(zone).date() == day]
    alternatives = []
    for hour in hours:
        if hour.time < now or (selected.selected and hour.time == selected.selected.time):
            continue
        alternate = plan.model_copy(update={"session_at": hour.time})
        result = assess(select_hour(alternate, series.timezone, data, now), policy, now)
        alternatives.append(
            dto.ComparisonSlot(
                time=hour.time,
                heat_index_c=result.heat_index_c,
                recommendation=result.recommendation,
                reason=result.reason,
                caution_c=result.caution_c,
                stop_c=result.stop_c,
            )
        )
    return dto.Preview(
        assessment=assess(selected, policy, now), hourly=hours, alternatives=alternatives
    )


@router.post("/assessment", status_code=201)
def assessment(
    plan: dto.Plan,
    coach: Coach,
    session: RequestSession,
    weather: WeatherProvider,
    request: Request,
) -> dto.Assessment:
    """Record start-time planning advice. Official restrictions and actual conditions prevail."""
    series, _ = retrieve(session, coach, plan, weather)
    selected = dto.Forecast.model_validate(series.model_dump(exclude={"hourly"}))
    policy = request.app.state.settings.heat_policies.get(plan.venue_id)
    result = assess(selected, policy, datetime.now(UTC))
    session.add(
        HeatAssessment(
            id=result.id,
            venue_id=plan.venue_id,
            assessed_at=result.assessed_at,
            payload=result.model_dump(mode="json", exclude={"explanation"}),
        )
    )
    session.flush()
    return result


@router.get("/assessment/history")
def history(
    team_id: UUID,
    venue_id: UUID,
    coach: Coach,
    session: RequestSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
) -> dto.History:
    """Original snapshots, newest first. Historical advice is never current clearance."""
    lookup(session, coach, team_id, venue_id)
    rows = session.scalars(
        select(HeatAssessment.payload)
        .where(HeatAssessment.venue_id == venue_id)
        .order_by(HeatAssessment.assessed_at.desc(), HeatAssessment.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return dto.History(
        items=[dto.Assessment.model_validate(r) for r in rows], limit=limit, offset=offset
    )
