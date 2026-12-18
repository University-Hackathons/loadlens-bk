from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, insert, select, text
from sqlalchemy.orm import Session

from app.modules.accounts.models import Profile
from app.modules.injuries import schemas as dto
from app.modules.injuries.models import (
    InjuryAccess,
    InjuryEvent,
    PrivateDescription,
)
from app.modules.injuries.models import InjuryReport as Report
from app.modules.injuries.models import InjuryReportUpdate as Update
from app.modules.teams.models import Team
from app.modules.training_logs.service import check_coach, check_team
from app.modules.wellness_logs.service import local_today


def audit(session: Session, actor: Profile, rows: list[Report], operation: str) -> None:
    if rows:
        session.execute(
            insert(InjuryAccess).inline(),
            [
                {
                    "id": uuid4(),
                    "actor_id": actor.id,
                    "athlete_id": r.athlete_id,
                    "report_id": r.id,
                    "operation": operation,
                }
                for r in rows
            ],
        )


def find(
    session: Session,
    actor: Profile,
    report_id: UUID,
    team_id: UUID | None = None,
    *,
    write: bool = False,
) -> Report:
    if actor.role == "coach":
        check_coach(session, actor, team_id)
    if write:
        # Serialize acknowledgement, revocation and deletion without granting coaches UPDATE.
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": str(report_id)}
        )
    query = select(Report).where(Report.id == report_id)
    if actor.role == "coach":
        query = query.where(Report.coach_id == actor.id, Report.team_id == team_id)
    else:
        query = query.where(Report.athlete_id == actor.id)
    row = session.scalar(query)
    if not row:
        raise HTTPException(404)
    return row


def timeline(session: Session, row: Report) -> list[Update]:
    return list(
        session.scalars(
            select(Update).where(Update.report_id == row.id).order_by(Update.created_at, Update.id)
        )
    )


def detail(session: Session, actor: Profile, row: Report) -> dto.Detail:
    updates = timeline(session, row)
    note = session.get(PrivateDescription, row.id) if row.athlete_id == actor.id else None
    acknowledged = any(u.kind == "acknowledged" and u.share_id == row.share_id for u in updates)
    summary = dto.Summary.model_validate(row)
    summary.acknowledged = acknowledged
    return dto.Detail(
        **summary.model_dump(),
        description=note.description if note else None,
        updates=[dto.Update.model_validate(u) for u in updates],
    )


def history(
    session: Session,
    actor: Profile,
    team_id: UUID | None,
    status: dto.Status | None,
    limit: int,
    offset: int,
) -> dto.History:
    query = select(Report)
    if actor.role == "coach":
        check_coach(session, actor, team_id)
        query = query.where(Report.coach_id == actor.id)
    else:
        query = query.where(Report.athlete_id == actor.id)
    if team_id:
        query = query.where(Report.team_id == team_id)
    if status:
        query = query.where(Report.status == status)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = list(
        session.scalars(
            query.order_by(Report.report_date.desc(), Report.created_at.desc(), Report.id)
            .limit(limit)
            .offset(offset)
        )
    )
    audit(session, actor, rows, "list")
    shares = [r.share_id for r in rows if r.share_id]
    known = (
        set(
            session.scalars(
                select(Update.share_id).where(
                    Update.kind == "acknowledged", Update.share_id.in_(shares)
                )
            )
        )
        if shares
        else set()
    )
    items = [dto.Summary.model_validate(r) for r in rows]
    for item, r in zip(items, rows, strict=True):
        item.acknowledged = r.share_id in known
    return dto.History(items=items, total=total, limit=limit, offset=offset)


def record(
    session: Session,
    actor: Profile,
    row: Report,
    kind: str,
    action: str | None = None,
    *,
    notify: bool = True,
    note: str | None = None,
) -> dto.Detail:
    if actor.role == "athlete" and (kind != "updated" or notify):
        row.updated_at = datetime.now(UTC)
    session.flush()
    audit(session, actor, [row], kind)
    session.add(
        Update(
            report_id=row.id,
            actor_id=actor.id,
            kind=kind,
            action=action,
            note=note,
            share_id=row.share_id,
            pain_severity=row.pain_severity if kind in ("created", "updated") else None,
        )
    )
    if notify and row.share_id and row.coach_id:
        recipient = row.coach_id if actor.id == row.athlete_id else row.athlete_id
        session.execute(
            insert(InjuryEvent)
            .inline()
            .values(
                id=uuid4(),
                report_id=row.id,
                recipient_id=recipient,
                share_id=row.share_id,
                kind=kind,
            )
        )
    session.flush()
    return detail(session, actor, row)


def create(session: Session, actor: Profile, data: dto.Create, days: int) -> dto.Detail:
    today = local_today(actor.timezone)
    day = data.report_date or today
    if not data.onset_date <= day <= today:
        raise HTTPException(422)
    check_team(session, data.team_id)
    row = Report(
        **data.model_dump(exclude={"description", "report_date"}),
        athlete_id=actor.id,
        status="active",
        report_date=day,
        expires_at=datetime.now(UTC) + timedelta(days=days),
    )
    session.add(row)
    session.flush()
    if data.description:
        session.add(PrivateDescription(report_id=row.id, description=data.description))
    return record(session, actor, row, "created")


def withdraw(row: Report) -> None:
    row.share_id = None
    row.shared_at = None
    row.coach_id = None


def edit(session: Session, actor: Profile, row: Report, data: dto.Edit) -> dto.Detail:
    if row.status == "closed":
        raise HTTPException(409)
    if data.onset_date and data.onset_date > row.report_date:
        raise HTTPException(422)
    changes = data.model_dump(exclude_unset=True, exclude={"description"})
    for key, value in changes.items():
        setattr(row, key, value)
    if data.status == "closed":
        withdraw(row)
    if "description" in data.model_fields_set:
        note = session.get(PrivateDescription, row.id)
        if data.description:
            if note:
                note.description = data.description
            else:
                session.add(PrivateDescription(report_id=row.id, description=data.description))
        elif note:
            session.delete(note)
    if data.status == "closed":
        return record(session, actor, row, "closed")
    return record(session, actor, row, "updated", notify=bool(changes))


def share(session: Session, actor: Profile, row: Report, data: dto.Share) -> dto.Detail:
    if row.status == "closed" or row.share_id:
        raise HTTPException(409)
    check_team(session, data.team_id)
    team = session.get(Team, data.team_id)
    if not team or team.archived_at:
        raise HTTPException(404)
    row.team_id = team.id
    row.coach_id = team.owner_id
    row.shared_at = datetime.now(UTC)
    row.share_id = uuid4()
    return record(session, actor, row, "shared")


def coach_update(
    session: Session,
    actor: Profile,
    row: Report,
    action: str | None = None,
    note: str | None = None,
) -> dto.Detail:
    acknowledged = session.scalar(
        select(Update.id).where(
            Update.report_id == row.id,
            Update.share_id == row.share_id,
            Update.kind == "acknowledged",
        )
    )
    if action:
        if not acknowledged:
            raise HTTPException(409)
        return record(session, actor, row, "follow_up", action, note=note)
    if acknowledged:
        audit(session, actor, [row], "read")
        return detail(session, actor, row)
    return record(session, actor, row, "acknowledged")
