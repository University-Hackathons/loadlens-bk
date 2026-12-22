from hashlib import sha256
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db.base import Base
from app.modules.accounts.models import Profile
from app.modules.planner.models import AthleteSessionAssignment, PlannedSession
from app.modules.sync.models import Receipt
from app.modules.teams.models import Team
from app.modules.training_logs import schemas as dto
from app.modules.training_logs.models import DeletedSubmission, TrainingLog

# A separate selectable avoids ever loading notes or sync keys for a coach.
coach_logs = (
    text("SELECT * FROM loadlens.coach_training_logs")
    .columns(
        *(
            Base.metadata.tables["loadlens.training_logs"].c[name]
            for name in dto.TeamLog.model_fields
        )
    )
    .subquery()
)


def check_team(session: Session, team_id: UUID | None) -> None:
    if team_id and not session.scalar(
        text("SELECT loadlens.lock_training_team(:id)"), {"id": team_id}
    ):
        raise HTTPException(404)


def check_coach(session: Session, actor: Profile, team_id: UUID | None) -> None:
    if team_id is None:
        raise HTTPException(422)
    team = session.get(Team, team_id)
    if not team or team.owner_id != actor.id or team.archived_at:
        raise HTTPException(404)


def create(session: Session, athlete: Profile, data: dto.CreateLog) -> tuple[TrainingLog, bool]:
    # own_profile holds a row lock until commit. Concurrent submissions by the same
    # athlete therefore see the first commit before checking the key at READ COMMITTED.
    digest = sha256(data.model_dump_json().encode()).hexdigest()
    existing = session.scalar(
        select(TrainingLog).where(
            TrainingLog.athlete_id == athlete.id, TrainingLog.idempotency_id == data.idempotency_id
        )
    )
    if existing:
        if existing.submission_hash != digest:
            raise HTTPException(409)
        return existing, False
    if session.get(DeletedSubmission, (athlete.id, data.idempotency_id)) or session.get(
        Receipt, (athlete.id, "training", data.idempotency_id)
    ):
        raise HTTPException(409)
    check_team(session, data.team_id)
    check_plan(session, athlete, data.planned_session_id, data.team_id)
    log = TrainingLog(**data.model_dump(), athlete_id=athlete.id, submission_hash=digest)
    session.add(log)
    session.flush()
    return log, True


def own_log(session: Session, athlete: Profile, log_id: UUID) -> TrainingLog:
    log = session.get(TrainingLog, log_id)
    if not log or log.athlete_id != athlete.id:
        raise HTTPException(404)
    return log


def check_plan(
    session: Session, athlete: Profile, plan_id: UUID | None, team_id: UUID | None
) -> None:
    if plan_id:
        plan = session.get(PlannedSession, plan_id)
        if (
            not plan
            or plan.status not in ("scheduled", "completed")
            or (plan.athlete_id != athlete.id and (not team_id or plan.team_id != team_id))
        ):
            raise HTTPException(422)


def planned_options(
    session: Session, athlete: Profile, *, upcoming: bool, limit: int
) -> list[dto.PlannedOption]:
    """Return the athlete's visible plan and prescribed overrides, including legacy plans."""
    plan = PlannedSession
    assignment = AthleteSessionAssignment
    query = select(
        plan.id,
        plan.title,
        plan.session_at,
        plan.team_id,
        func.coalesce(assignment.duration_minutes, plan.duration_minutes).label("duration_minutes"),
        func.coalesce(assignment.expected_rpe, plan.expected_rpe).label("expected_rpe"),
    ).outerjoin(
        assignment,
        (assignment.planned_session_id == plan.id) & (assignment.athlete_id == athlete.id),
    )
    if upcoming:
        query = query.where(plan.status == "scheduled", plan.session_at > func.now()).order_by(
            plan.session_at, plan.id
        )
    else:
        query = query.where(plan.status.in_(("scheduled", "completed"))).order_by(
            plan.session_at.desc(), plan.id
        )
    return [
        dto.PlannedOption.model_validate(row)
        for row in session.execute(query.limit(limit)).mappings()
    ]


def edit(session: Session, athlete: Profile, log: TrainingLog, data: dto.EditLog) -> None:
    team_id = data.team_id if "team_id" in data.model_fields_set else log.team_id
    plan_id = (
        data.planned_session_id
        if "planned_session_id" in data.model_fields_set
        else log.planned_session_id
    )
    check_team(session, team_id)
    if (plan_id, team_id) != (log.planned_session_id, log.team_id):
        check_plan(session, athlete, plan_id, team_id)
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(log, key, value)
    session.flush()
    session.refresh(log)


def remove(session: Session, athlete: Profile, log: TrainingLog) -> None:
    session.add(DeletedSubmission(athlete_id=athlete.id, idempotency_id=log.idempotency_id))
    session.delete(log)
