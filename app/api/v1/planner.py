from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select

from app.api.dependencies.authorization import RequestSession
from app.api.dependencies.readiness import Engine
from app.api.v1.heat import WeatherProvider
from app.api.v1.teams import Accessible, Athlete, Coach, Owned, Participant, owned_team
from app.core.errors import ErrorResponse
from app.modules.coach_risk.models import CoachingAction
from app.modules.planner import schemas as dto
from app.modules.planner import service
from app.modules.planner.models import PlannedSession as Plan
from app.modules.planner.preview import preview
from app.modules.teams.models import Team
from app.modules.teams.service import visible_teams
from app.modules.wellness_logs.schemas import LocalDate

router = APIRouter(
    prefix="/planned-sessions",
    tags=["Session planner"],
    responses={
        code: {"model": ErrorResponse, "description": message}
        for code, message in {
            401: "Authentication required",
            403: "Account or role not permitted",
            404: "Team, venue or assignment unavailable",
            409: "Invalid session transition",
            422: "Invalid plan, dates or assignment",
        }.items()
    },
)


@router.post("", status_code=201)
def create(data: dto.Create, coach: Coach, session: RequestSession) -> dto.SessionView:
    """Save a team draft or publish an assigned session. Loads remain estimates."""
    owned_team(data.team_id, session, coach)
    return service.save(session, data)


@router.get("")
def calendar(
    team: Owned, session: RequestSession, day: LocalDate, period: Literal["week", "month"] = "week"
) -> dto.Calendar:
    """Venue-local Monday week or calendar month containing day. End is exclusive."""
    return service.calendar(session, team.id, day, period)


@router.post("/preview")
def what_if(
    data: dto.Scenario,
    coach: Coach,
    session: RequestSession,
    engine: Engine,
    weather: WeatherProvider,
    request: Request,
) -> dto.Preview:
    """Compare current team-visible metrics with the proposed load. No records are written."""
    owned_team(data.team_id, session, coach)
    return preview(session, data, engine, weather, request.app.state.settings.heat_policies)


@router.get("/upcoming")
def upcoming(
    athlete: Athlete,
    session: RequestSession,
    team_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[dto.SessionView]:
    """Only the athlete's own effective assignment is returned."""
    teams = visible_teams(athlete)
    if team_id:
        teams = teams.where(Team.id == team_id)
        if not session.scalar(teams):
            raise HTTPException(404)
    team = teams.subquery()
    plans = session.scalars(
        select(Plan)
        .join(team, team.c.id == Plan.team_id)
        .where(Plan.status == "scheduled", Plan.session_at >= datetime.now(UTC))
        .order_by(Plan.session_at, Plan.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return service.views(session, plans, athlete_id=athlete.id)


@router.get("/{plan_id}")
def detail(
    plan_id: UUID, team: Accessible, actor: Participant, session: RequestSession
) -> dto.SessionView:
    plan = service.get(session, team.id, plan_id)
    return service.views(session, [plan], athlete_id=actor.id if actor.role == "athlete" else None)[
        0
    ]


@router.patch("/{plan_id}")
def edit(plan_id: UUID, data: dto.Edit, team: Owned, session: RequestSession) -> dto.SessionView:
    """Assignments replace the roster. Omit them to retain eligible athletes."""
    return service.edit(session, service.get(session, team.id, plan_id), data)


@router.post("/{plan_id}/cancel")
def cancel(plan_id: UUID, team: Owned, session: RequestSession) -> dto.SessionView:
    return service.edit(
        session, service.get(session, team.id, plan_id), dto.Edit(status="cancelled")
    )


@router.post("/{plan_id}/adjustments", status_code=201)
def record(
    plan_id: UUID, team: Owned, session: RequestSession, data: dto.Adjustment
) -> dto.AdjustmentView:
    """Record a private coaching adjustment. PATCH the plan to change the prescription."""
    plan = service.get(session, team.id, plan_id)
    if plan.status == "cancelled":
        raise HTTPException(409)
    if not any(
        a.athlete_id == data.athlete_id for a in service.views(session, [plan])[0].assignments
    ):
        raise HTTPException(404)
    event = CoachingAction(
        team_id=team.id, coach_id=team.owner_id, planned_session_id=plan_id, **data.model_dump()
    )
    session.add(event)
    session.flush()
    return dto.AdjustmentView.model_validate(event)


@router.get("/{plan_id}/adjustments")
def adjustments(
    plan_id: UUID,
    team: Owned,
    session: RequestSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[dto.AdjustmentView]:
    service.get(session, team.id, plan_id)
    actions = session.scalars(
        select(CoachingAction)
        .where(
            CoachingAction.team_id == team.id,
            CoachingAction.planned_session_id == plan_id,
            CoachingAction.coach_id == team.owner_id,
        )
        .order_by(CoachingAction.recorded_at.desc(), CoachingAction.id)
        .limit(limit)
        .offset(offset)
    )
    return [dto.AdjustmentView.model_validate(a) for a in actions]
