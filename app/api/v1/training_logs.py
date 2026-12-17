from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select

from app.api.dependencies.authorization import RequestSession, require_roles
from app.core.errors import ErrorResponse
from app.modules.accounts.models import Profile
from app.modules.training_logs import schemas as dto
from app.modules.training_logs import service
from app.modules.training_logs.models import DeletedSubmission, PlannedSession, TrainingLog

router = APIRouter(
    prefix="/training-logs",
    tags=["Training logs"],
    responses={
        code: {"model": ErrorResponse, "description": description}
        for code, description in {
            401: "Authentication required",
            403: "Account or role not permitted",
            404: "Log or team unavailable",
            409: "Submission key reused or deleted",
            422: "Invalid input or missing coach team context",
        }.items()
    },
)
Athlete = Annotated[Profile, Depends(require_roles("athlete"))]
Reader = Annotated[Profile, Depends(require_roles("athlete", "coach"))]


@router.post(
    "", status_code=201, responses={200: {"model": dto.PersonalLog, "description": "Replay"}}
)
def create_log(
    data: dto.CreateLog, session: RequestSession, athlete: Athlete, response: Response
) -> dto.PersonalLog:
    """Submit a completed session. Reuse the same UUID and payload on retry."""
    log, created = service.create(session, athlete, data)
    if not created:
        response.status_code = 200
    return dto.PersonalLog.model_validate(log)


@router.get("")
def history(
    session: RequestSession,
    actor: Reader,
    team_id: UUID | None = None,
    activity: dto.Activity | None = None,
    start: dto.Instant | None = None,
    until: dto.Instant | None = None,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dto.History:
    """Newest first, inclusive start and exclusive until. Coaches must specify team_id."""
    if start and until and start >= until:
        raise HTTPException(422)
    if actor.role == "coach":
        service.check_coach(session, actor, team_id)
        source = service.coach_logs
        query = select(source)
    else:
        source = select(TrainingLog).subquery()
        query = select(source).where(source.c.athlete_id == actor.id)
    if team_id:
        query = query.where(source.c.team_id == team_id)
    if start:
        query = query.where(source.c.session_at >= start)
    if until:
        query = query.where(source.c.session_at < until)
    if activity:
        query = query.where(source.c.activity == activity)
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.execute(
        query.order_by(source.c.session_at.desc(), source.c.id.desc()).offset(offset).limit(limit)
    )
    model = dto.TeamLog if actor.role == "coach" else dto.PersonalLog
    return dto.History(
        items=[model.model_validate(row) for row in rows.mappings()],
        total=total or 0,
        offset=offset,
        limit=limit,
    )


@router.get("/planned-sessions")
def planned_sessions(session: RequestSession, athlete: Athlete) -> list[dto.PlannedOption]:
    rows = session.scalars(
        select(PlannedSession)
        .where(PlannedSession.athlete_id == athlete.id)
        .order_by(PlannedSession.session_at.desc(), PlannedSession.id)
        .limit(100)
    )
    return [dto.PlannedOption.model_validate(row) for row in rows]


@router.get("/{log_id}")
def read_log(
    log_id: UUID, session: RequestSession, actor: Reader, team_id: UUID | None = None
) -> dto.PersonalLog | dto.TeamLog:
    """Coaches must specify team_id and receive only shared session metrics."""
    if actor.role == "coach":
        service.check_coach(session, actor, team_id)
        source = service.coach_logs
        row = (
            session.execute(
                select(source).where(source.c.team_id == team_id, source.c.id == log_id)
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise HTTPException(404)
        return dto.TeamLog.model_validate(row)
    log = service.own_log(session, actor, log_id)
    if team_id and team_id != log.team_id:
        raise HTTPException(404)
    return dto.PersonalLog.model_validate(log)


@router.patch("/{log_id}")
def edit_log(
    log_id: UUID, data: dto.EditLog, session: RequestSession, athlete: Athlete
) -> dto.PersonalLog:
    """Edit your session. Pass null to clear notes, planned session or team association."""
    log = service.own_log(session, athlete, log_id)
    service.check_team(session, data.team_id if "team_id" in data.model_fields_set else log.team_id)
    if (
        "planned_session_id" in data.model_fields_set
        and data.planned_session_id != log.planned_session_id
    ):
        service.check_plan(session, athlete, data.planned_session_id)
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(log, key, value)
    session.flush()
    session.refresh(log)
    return dto.PersonalLog.model_validate(log)


@router.delete("/{log_id}", status_code=204)
def delete_log(log_id: UUID, session: RequestSession, athlete: Athlete) -> Response:
    """Permanently delete the session and retire its offline submission key."""
    log = service.own_log(session, athlete, log_id)
    session.add(DeletedSubmission(athlete_id=athlete.id, idempotency_id=log.idempotency_id))
    session.delete(log)
    return Response(status_code=204)
