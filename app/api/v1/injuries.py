from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select

from app.api.dependencies.authorization import RequestSession
from app.api.v1.teams import Athlete, Coach, Participant
from app.core.errors import ErrorResponse
from app.modules.injuries import schemas as dto
from app.modules.injuries import service
from app.modules.injuries.models import InjuryEvent, InjuryReport

router = APIRouter(
    prefix="/injury-reports",
    tags=["Private pain reports"],
    responses={
        k: {"model": ErrorResponse, "description": v}
        for k, v in {
            401: "Sign in required",
            403: "Account or consent unavailable",
            404: "Report or team unavailable",
            409: "Invalid transition",
            422: "Invalid fields or team context",
        }.items()
    },
)
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100000)]


@router.get("/guidance")
def guidance(request: Request) -> dto.Guidance:
    """Public emergency and support information. No report or sign-in needed."""
    return dto.Guidance(retention_days=request.app.state.settings.injury_retention_days)


@router.post("", status_code=201)
def create(
    data: dto.Create, athlete: Athlete, session: RequestSession, request: Request
) -> dto.Detail:
    """Private even when a relevant team is specified. Requires explicit injury-v1 consent."""
    return service.create(session, athlete, data, request.app.state.settings.injury_retention_days)


@router.get("")
def history(
    actor: Participant,
    session: RequestSession,
    team_id: UUID | None = None,
    status: dto.Status | None = None,
    limit: Limit = 25,
    offset: Offset = 0,
) -> dto.History:
    """Own history or explicitly shared reports. Coaches must supply team_id."""
    return service.history(session, actor, team_id, status, limit, offset)


@router.get("/notifications")
def notifications(
    actor: Participant, session: RequestSession, limit: Limit = 25, offset: Offset = 0
) -> list[dto.Event]:
    """Recipient-only events with live access checks. No symptom text or severity."""
    rows = session.execute(
        select(InjuryEvent, InjuryReport)
        .join(InjuryReport)
        .where(InjuryEvent.recipient_id == actor.id)
        .order_by(InjuryEvent.created_at.desc(), InjuryEvent.id)
        .limit(limit)
        .offset(offset)
    ).all()
    service.audit(session, actor, [r[1] for r in rows], "notification")
    return [dto.Event.model_validate(r[0]) for r in rows]


@router.get("/{report_id}")
def read(
    report_id: UUID, actor: Participant, session: RequestSession, team_id: UUID | None = None
) -> dto.Detail:
    row = service.find(session, actor, report_id, team_id)
    service.audit(session, actor, [row], "read")
    return service.detail(session, actor, row)


def own_report(report_id: UUID, athlete: Athlete, session: RequestSession) -> InjuryReport:
    return service.find(session, athlete, report_id, write=True)


def shared_report(
    report_id: UUID, team_id: UUID, coach: Coach, session: RequestSession
) -> InjuryReport:
    return service.find(session, coach, report_id, team_id, write=True)


Own = Annotated[InjuryReport, Depends(own_report)]
Shared = Annotated[InjuryReport, Depends(shared_report)]


@router.patch("/{report_id}")
def edit(row: Own, data: dto.Edit, athlete: Athlete, session: RequestSession) -> dto.Detail:
    """Update a self-report. Use null to erase the private description."""
    return service.edit(session, athlete, row, data)


@router.post("/{report_id}/close")
def close(row: Own, athlete: Athlete, session: RequestSession) -> dto.Detail:
    """End sharing and the active signal. Closing never grants return-to-play clearance."""
    return service.edit(session, athlete, row, dto.Edit(status="closed"))


@router.post("/{report_id}/share")
def share(row: Own, data: dto.Share, athlete: Athlete, session: RequestSession) -> dto.Detail:
    """Allow one team's owner to see current structured fields and the active signal only."""
    return service.share(session, athlete, row, data)


@router.delete("/{report_id}/share")
def revoke(row: Own, athlete: Athlete, session: RequestSession) -> dto.Detail:
    if not row.share_id:
        raise HTTPException(409)
    service.withdraw(row)
    return service.record(session, athlete, row, "revoked")


@router.post("/{report_id}/acknowledge")
def acknowledge(row: Shared, coach: Coach, session: RequestSession) -> dto.Detail:
    """Idempotent acknowledgement within the current sharing period."""
    return service.coach_update(session, coach, row)


@router.post("/{report_id}/follow-up")
def follow_up(row: Shared, data: dto.FollowUp, coach: Coach, session: RequestSession) -> dto.Detail:
    """Record a follow-up action and optional shared note after acknowledgement."""
    return service.coach_update(session, coach, row, data.action, data.note)


@router.delete("/{report_id}", status_code=204)
def erase(row: Own, athlete: Athlete, session: RequestSession) -> Response:
    """Erase this report, its description, updates and notification events."""
    service.audit(session, athlete, [row], "deleted")
    session.delete(row)
    session.flush()
    return Response(status_code=204)
