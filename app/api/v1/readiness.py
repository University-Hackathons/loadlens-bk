from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from app.api.dependencies.authorization import RequestSession, require_roles
from app.core.errors import ErrorResponse
from app.modules.accounts.models import Profile
from app.modules.readiness import service
from app.modules.readiness.schemas import Assessment, History
from app.modules.wellness_logs.schemas import LocalDate

router = APIRouter(
    prefix="/readiness",
    tags=["Readiness"],
    responses={
        status: {"model": ErrorResponse, "description": description}
        for status, description in {
            401: "Authentication required",
            403: "Account or role not permitted",
            404: "Team or athlete inaccessible",
            409: "Local day changed during evaluation, retry the request",
            422: "Invalid date range or context",
        }.items()
    },
)
Athlete = Annotated[Profile, Depends(require_roles("athlete"))]
Coach = Annotated[Profile, Depends(require_roles("coach"))]
Reader = Annotated[Profile, Depends(require_roles("athlete", "coach"))]


def get_engine(request: Request) -> service.Readiness:
    return service.Readiness(
        service.policy(request.app.state.settings),
        getattr(request.app.state, "readiness_provider", service.no_context),
    )


Engine = Annotated[service.Readiness, Depends(get_engine)]


@router.get("/me")
def personal(
    engine: Engine, session: RequestSession, athlete: Athlete, day: LocalDate | None = None
) -> Assessment:
    """Coaching discussion only. GREEN never grants medical clearance."""
    return engine.single(session, athlete, day)


@router.get("/athletes/{athlete_id}")
def team(
    athlete_id: UUID,
    team_id: UUID,
    engine: Engine,
    session: RequestSession,
    coach: Coach,
    day: LocalDate | None = None,
) -> Assessment:
    """Assess only observations available to the owning coach within this team."""
    return engine.single(session, coach, day, athlete_id, team_id)


@router.get("/history")
def history(
    engine: Engine,
    session: RequestSession,
    actor: Reader,
    start: LocalDate | None = None,
    until: LocalDate | None = None,
    athlete_id: UUID | None = None,
    team_id: UUID | None = None,
) -> History:
    """Reconstructed local dates [start, until), default 28 days, maximum 90.
    Coaches must specify both athlete_id and team_id.
    """
    return engine.history(session, actor, start, until, athlete_id, team_id)


@router.post("/recalculate")
def recalculate(
    engine: Engine, session: RequestSession, athlete: Athlete, day: LocalDate | None = None
) -> Assessment:
    """Re-evaluate one personal date using the current server policy and available observations."""
    return engine.single(session, athlete, day, force=True)
