from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies.authorization import RequestSession, require_roles
from app.api.dependencies.readiness import Engine
from app.core.errors import ErrorResponse
from app.modules.accounts.models import Profile
from app.modules.dashboard.schemas import AthleteDashboard
from app.modules.dashboard.service import athlete_dashboard

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])
Athlete = Annotated[Profile, Depends(require_roles("athlete"))]


@router.get(
    "/athlete",
    responses={
        code: {"model": ErrorResponse, "description": description}
        for code, description in {
            401: "Authentication required",
            403: "Active, consented athlete required",
            404: "Profile not provisioned",
            409: "Local day changed during evaluation, retry the request",
        }.items()
    },
)
def dashboard(session: RequestSession, athlete: Athlete, engine: Engine) -> AthleteDashboard:
    """Personal dashboard with active memberships, five recent logs and five upcoming plans.

    Daily analytics include today. Readiness uses completed training days and today's
    check-in. An unavailable notification count is unknown. GREEN is never medical clearance.
    """
    return athlete_dashboard(session, athlete, engine)
