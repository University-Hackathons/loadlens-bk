from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.dependencies.authorization import RequestSession
from app.api.dependencies.readiness import Engine
from app.api.v1.teams import Coach, Owned
from app.core.errors import ErrorResponse
from app.modules.analytics.service import coach_scope
from app.modules.coach_risk import schemas as dto
from app.modules.coach_risk import service
from app.modules.readiness.schemas import History, Status
from app.modules.wellness_logs.schemas import LocalDate

router = APIRouter(
    prefix="/teams/{team_id}/dashboard",
    tags=["Coach squad dashboard"],
    responses={
        code: {"model": ErrorResponse, "description": message}
        for code, message in {
            401: "Authentication required",
            403: "Active coach required",
            404: "Team or athlete unavailable",
            409: "Flag changed, refresh the dashboard",
            422: "Invalid filters, date or action",
        }.items()
    },
)
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Day = Annotated[
    LocalDate | None, Query(alias="date", description="Athlete-local date (YYYY-MM-DD)")
]


def filtered(
    team: Owned,
    session: RequestSession,
    engine: Engine,
    day: Day = None,
    status: Status | None = None,
    name: Annotated[str, Query(max_length=100, pattern=r"^[^\x00]*$")] = "",
    missing_check_in: bool | None = None,
    missing_training: bool | None = None,
) -> tuple[dto.Counts, list[service.Result]]:
    size, rows = service.roster(session, team, engine, day, name=name)
    if status:
        rows = [r for r in rows if r.athlete.readiness.status == status]
    if missing_check_in is not None:
        rows = [
            r
            for r in rows
            if (r.athlete.compliance.check_in == "missing_or_private") == missing_check_in
        ]
    if missing_training is not None:
        rows = [
            r
            for r in rows
            if (r.athlete.compliance.training == "missing_or_private") == missing_training
        ]
    return service.summary(team, size, rows), rows


Selection = Annotated[tuple[dto.Counts, list[service.Result]], Depends(filtered)]


@router.get("")
@router.get("/counts")
def overview(selection: Selection) -> dto.Counts:
    """Filtered counts and average team-visible coverage before pagination."""
    return selection[0]


@router.get("/athletes")
def athletes(selection: Selection, limit: Limit = 25, offset: Offset = 0) -> dto.Squad:
    """RED, AMBER, INSUFFICIENT_DATA, GREEN. Pending flags first within each status."""
    summary, rows = selection
    return dto.Squad(
        **summary.model_dump(),
        limit=limit,
        offset=offset,
        items=[r.athlete for r in rows[offset : offset + limit]],
    )


@router.get("/compliance")
def compliance(selection: Selection, limit: Limit = 25, offset: Offset = 0) -> dto.CompliancePage:
    """Unshared and absent observations are indistinguishable. Shared rest counts as logged."""
    summary, rows = selection
    return dto.CompliancePage(
        total=summary.total,
        limit=limit,
        offset=offset,
        items=[
            dto.ComplianceItem(
                athlete_id=r.athlete.athlete_id,
                name=r.athlete.display_name,
                day=r.analytics.day,
                status=r.athlete.readiness.status,
                **r.athlete.compliance.model_dump(),
            )
            for r in rows[offset : offset + limit]
        ],
    )


@router.get("/athletes/{athlete_id}")
def detail(
    team: Owned, session: RequestSession, engine: Engine, athlete_id: UUID, day: Day = None
) -> dto.Review:
    """Selected date, 14-day trends, explicitly shared scores and latest 25 coaching events."""
    row = service.single(session, team, engine, athlete_id, day)
    return dto.Review(
        team=dto.Team.model_validate(team),
        athlete=row.athlete,
        analytics=row.analytics,
        wellness=row.wellness,
        trends=row.trends,
        actions=service.actions(session, team, athlete_id, 25, 0),
    )


@router.get("/athletes/{athlete_id}/history")
def history(
    team: Owned,
    coach: Coach,
    session: RequestSession,
    engine: Engine,
    athlete_id: UUID,
    start: LocalDate | None = None,
    until: LocalDate | None = None,
) -> History:
    """Reconstruct team-visible readiness for [start, until), maximum 90 local days."""
    return engine.history(session, coach, start, until, athlete_id, team.id)


@router.get("/athletes/{athlete_id}/actions")
def actions(
    team: Owned, session: RequestSession, athlete_id: UUID, limit: Limit = 25, offset: Offset = 0
) -> list[dto.CoachingRecord]:
    coach_scope(session, athlete_id, team.id)
    return service.actions(session, team, athlete_id, limit, offset)


@router.post("/athletes/{athlete_id}/actions", status_code=201)
def record(
    team: Owned, session: RequestSession, athlete_id: UUID, data: dto.CoachingInput
) -> dto.CoachingRecord:
    """Append a coaching note without changing any athlete observation."""
    coach_scope(session, athlete_id, team.id)
    return service.record(team, session, athlete_id, data)


@router.post("/athletes/{athlete_id}/review")
def review(
    team: Owned, session: RequestSession, engine: Engine, athlete_id: UUID, data: dto.FlagInput
) -> dto.CoachingRecord:
    """Mark the exact flag reviewed, leaving it pending."""
    return service.flag_event(team, session, engine, athlete_id, data, "review")


@router.post("/athletes/{athlete_id}/acknowledge")
def acknowledge(
    team: Owned, session: RequestSession, engine: Engine, athlete_id: UUID, data: dto.FlagInput
) -> dto.CoachingRecord:
    """Acknowledge the exact flag idempotently. Readiness is unchanged."""
    return service.flag_event(team, session, engine, athlete_id, data, "acknowledge")
