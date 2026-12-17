from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import update

from app.api.dependencies.authorization import RequestSession, require_roles
from app.core.errors import ErrorResponse
from app.modules.accounts.models import Profile
from app.modules.wellness_logs import schemas as dto
from app.modules.wellness_logs import service
from app.modules.wellness_logs.models import WellnessLog

router = APIRouter(
    prefix="/wellness-logs",
    tags=["Daily wellness"],
    responses={
        code: {"model": ErrorResponse, "description": description}
        for code, description in {
            401: "Authentication required",
            403: "Account or role not permitted",
            404: "Team unavailable",
            409: "Submission key reused with different data",
            422: "Invalid scores, date or team context",
        }.items()
    },
)
Athlete = Annotated[Profile, Depends(require_roles("athlete"))]
Reader = Annotated[Profile, Depends(require_roles("athlete", "coach"))]


@router.get("/today")
def today(session: RequestSession, athlete: Athlete) -> dto.Today:
    """Resolve today's local date. A null record means the athlete hasn't checked in."""
    day = service.local_today(athlete.timezone)
    log = service.daily(session, athlete.id, day)
    return dto.Today(wellness_date=day, record=dto.PersonalLog.model_validate(log) if log else None)


@router.post("", responses={201: {"model": dto.PersonalLog, "description": "First check-in today"}})
def check_in(
    data: dto.CheckIn, session: RequestSession, athlete: Athlete, response: Response
) -> dto.PersonalLog:
    """Create or replace today's full check-in. Use a fresh key per edit. Notes stay private."""
    log, created = service.save(session, athlete, data)
    if created:
        response.status_code = 201
    return dto.PersonalLog.model_validate(log)


@router.get("")
def history(
    session: RequestSession,
    actor: Reader,
    team_id: UUID | None = None,
    start: dto.LocalDate | None = None,
    until: dto.LocalDate | None = None,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dto.History:
    """Local dates, inclusive start and exclusive until. Coaches must specify one owned team."""
    return service.history(session, actor, team_id, start, until, offset, limit)


@router.delete("/sharing/{team_id}", status_code=204)
def revoke_sharing(team_id: UUID, session: RequestSession, athlete: Athlete) -> Response:
    """Withdraw this team's access to all your wellness entries, retaining personal history."""
    session.execute(
        update(WellnessLog)
        .where(WellnessLog.athlete_id == athlete.id, WellnessLog.shared_team_id == team_id)
        .values(shared_team_id=None)
    )
    return Response(status_code=204)
