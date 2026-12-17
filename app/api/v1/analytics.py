from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from app.api.dependencies.authorization import RequestSession, require_roles
from app.core.errors import ErrorResponse
from app.modules.accounts.models import Profile
from app.modules.analytics import schemas as dto
from app.modules.analytics import service
from app.modules.wellness_logs.schemas import LocalDate

router = APIRouter(
    prefix="/analytics",
    tags=["Analytics"],
    responses={
        status: {"model": ErrorResponse, "description": description}
        for status, description in {
            401: "Authentication required",
            403: "Account or role not permitted",
            404: "Team or athlete inaccessible",
            409: "Day already has training",
            422: "Invalid date range or context",
        }.items()
    },
)
Athlete = Annotated[Profile, Depends(require_roles("athlete"))]
Coach = Annotated[Profile, Depends(require_roles("coach"))]
Reader = Annotated[Profile, Depends(require_roles("athlete", "coach"))]


@router.get("/me")
def personal(
    session: RequestSession, athlete: Athlete, day: LocalDate | None = None
) -> dto.DailyAnalytics:
    """Personal snapshot, defaulting to the current local day."""
    return service.personal(session, athlete, day)


@router.get("/athletes/{athlete_id}")
def team_snapshot(
    athlete_id: UUID,
    team_id: UUID,
    session: RequestSession,
    coach: Coach,
    day: LocalDate | None = None,
) -> dto.DailyAnalytics:
    """Only visible observations for this athlete and owned team contribute."""
    return service.team_snapshot(session, athlete_id, team_id, day)


@router.get("/history")
def history(
    session: RequestSession,
    actor: Reader,
    start: LocalDate | None = None,
    until: LocalDate | None = None,
    athlete_id: UUID | None = None,
    team_id: UUID | None = None,
) -> dto.History:
    """Ascending local dates [start, until), default 28 days, maximum 366.
    Coaches supply both team_id and athlete_id. Athletes omit both.
    """
    return service.history(session, actor, start, until, athlete_id, team_id)


@router.post("/rest-days", status_code=204)
def confirm_rest(data: dto.RestConfirmation, session: RequestSession, athlete: Athlete) -> Response:
    """Confirm a local day without sessions. Omit shared_team_id for private rest."""
    service.confirm_rest(session, athlete, data)
    return Response(status_code=204)


@router.delete("/rest-days/{day}", status_code=204)
def remove_rest(day: LocalDate, session: RequestSession, athlete: Athlete) -> Response:
    """Withdraw confirmation. Without training this day becomes missing again."""
    service.remove_rest(session, athlete, day)
    return Response(status_code=204)
