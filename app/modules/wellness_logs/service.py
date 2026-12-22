from datetime import UTC, date, datetime
from hashlib import sha256
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import column, func, select, table, text
from sqlalchemy.orm import Session

from app.modules.accounts.models import Profile
from app.modules.teams.models import Team
from app.modules.wellness_logs import schemas as dto
from app.modules.wellness_logs.models import WellnessLog, WellnessSubmission

shared = table(
    "coach_wellness_logs", *(column(key) for key in dto.SharedLog.model_fields), schema="loadlens"
)


def local_today(timezone: str) -> date:
    return datetime.now(UTC).astimezone(ZoneInfo(timezone)).date()


def daily(session: Session, athlete_id: UUID, day: date) -> WellnessLog | None:
    return session.scalar(
        select(WellnessLog).where(
            WellnessLog.athlete_id == athlete_id, WellnessLog.wellness_date == day
        )
    )


def save(
    session: Session, athlete: Profile, data: dto.CheckIn, *, offline: bool = False
) -> tuple[WellnessLog, bool]:
    # own_profile serializes writes by this athlete, including timezone changes.
    digest = sha256(data.model_dump_json().encode()).hexdigest()
    prior = session.get(WellnessSubmission, (athlete.id, data.idempotency_id))
    if prior:
        if prior.digest != digest or prior.wellness_date != data.wellness_date:
            raise HTTPException(409)
        current = daily(session, athlete.id, prior.wellness_date)
        if current is None:
            raise HTTPException(409)
        return current, False
    today = local_today(athlete.timezone)
    if data.wellness_date > today or (not offline and data.wellness_date != today):
        raise HTTPException(422)
    if data.shared_team_id and not session.scalar(
        text("SELECT loadlens.lock_training_team(:team)"), {"team": data.shared_team_id}
    ):
        raise HTTPException(404)
    log = daily(session, athlete.id, data.wellness_date)
    created = log is None
    if log is None:
        log = WellnessLog(athlete_id=athlete.id, **data.model_dump())
        session.add(log)
    else:
        excluded = {"wellness_date"}
        if offline:
            # A minimal offline ratings update leaves omitted private notes and sharing intact.
            excluded.update({"notes", "shared_team_id"} - data.model_fields_set)
        for key, value in data.model_dump(exclude=excluded).items():
            setattr(log, key, value)
    session.add(
        WellnessSubmission(
            athlete_id=athlete.id,
            idempotency_id=data.idempotency_id,
            wellness_date=data.wellness_date,
            digest=digest,
        )
    )
    session.flush()
    session.refresh(log)
    return log, created


def history(
    session: Session,
    actor: Profile,
    team_id: UUID | None,
    start: date | None,
    until: date | None,
    offset: int,
    limit: int,
) -> dto.History:
    if start and until and start >= until:
        raise HTTPException(422)
    if actor.role == "coach":
        if team_id is None:
            raise HTTPException(422)
        team = session.get(Team, team_id)
        if not team or team.owner_id != actor.id or team.archived_at:
            raise HTTPException(404)
        query = select(shared).where(shared.c.shared_team_id == team_id)
        model: type[dto.SharedLog] = dto.SharedLog
    else:
        if team_id is not None:
            raise HTTPException(422)
        query = select(WellnessLog.__table__).where(WellnessLog.athlete_id == actor.id)
        model = dto.PersonalLog
    cols = query.selected_columns
    if start:
        query = query.where(cols.wellness_date >= start)
    if until:
        query = query.where(cols.wellness_date < until)
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.execute(
        query.order_by(cols.wellness_date.desc(), cols.athlete_id).offset(offset).limit(limit)
    ).mappings()
    return dto.History(
        items=[model.model_validate(row) for row in rows],
        total=total or 0,
        offset=offset,
        limit=limit,
    )
