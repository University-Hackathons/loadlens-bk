from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Date, cast, delete, func, select, text
from sqlalchemy.orm import Session

from app.modules.analytics.calculations import session_load
from app.modules.planner import schemas as dto
from app.modules.planner.models import AthleteSessionAssignment as Link
from app.modules.planner.models import PlannedSession as Plan
from app.modules.teams.models import Venue


def load(minutes: int, rpe: int) -> int:
    result = session_load(minutes, rpe)
    if result.value is None:
        raise HTTPException(422)
    return int(result.value)


def effective(a: dto.Assignment, minutes: int, rpe: int) -> dto.Assigned:
    duration = a.duration_minutes if a.duration_minutes is not None else minutes
    effort = a.expected_rpe if a.expected_rpe is not None else rpe
    return dto.Assigned(
        **a.model_dump(),
        effective_duration_minutes=duration,
        effective_rpe=effort,
        estimated_load=load(duration, effort),
    )


def calendar_range(day: date, period: Literal["week", "month"]) -> tuple[date, date]:
    try:
        if period == "week":
            start = day - timedelta(days=day.weekday())
            return start, start + timedelta(days=7)
        start = day.replace(day=1)
        return start, (start + timedelta(days=32)).replace(day=1)
    except OverflowError as exc:
        raise HTTPException(422) from exc


def members(session: Session, team_id: UUID, items: list[dto.Assignment]) -> dict[UUID, str]:
    ids = [a.athlete_id for a in items]
    if not ids:
        return {}
    rows = session.execute(
        text("""SELECT athlete_id,timezone FROM loadlens.analytics_members
        WHERE team_id=:team AND athlete_id=ANY(:ids)"""),
        {"team": team_id, "ids": ids},
    )
    zones = {row.athlete_id: row.timezone for row in rows}
    if len(zones) != len(ids):
        raise HTTPException(422)
    return zones


def venue(session: Session, team_id: UUID, venue_id: UUID) -> Venue:
    item = session.get(Venue, venue_id)
    if not item or item.team_id != team_id:
        raise HTTPException(404)
    return item


def get(session: Session, team_id: UUID, plan_id: UUID) -> Plan:
    item = session.get(Plan, plan_id)
    if not item or item.team_id != team_id:
        raise HTTPException(404)
    return item


def views(
    session: Session, plans: Sequence[Plan], *, athlete_id: UUID | None = None
) -> list[dto.SessionView]:
    if not plans:
        return []
    # RLS exposes just the signed-in athlete's row for personal reads.
    links = select(Link).where(Link.planned_session_id.in_([p.id for p in plans]))
    if athlete_id is not None:
        links = links.where(Link.athlete_id == athlete_id)
    grouped: dict[UUID, list[dto.Assignment]] = defaultdict(list)
    for row in session.scalars(links.order_by(Link.athlete_id)):
        grouped[row.planned_session_id].append(
            dto.Assignment.model_validate(row, from_attributes=True)
        )
    output = []
    for p in plans:
        assert p.duration_minutes is not None and p.expected_rpe is not None and p.team_id
        output.append(
            dto.SessionView(
                id=p.id,
                team_id=p.team_id,
                venue_id=p.venue_id,
                timezone=p.timezone,
                title=p.title,
                activity=p.activity,
                session_at=p.session_at,
                duration_minutes=p.duration_minutes,
                expected_rpe=p.expected_rpe,
                status=p.status,
                estimated_load=load(p.duration_minutes, p.expected_rpe),
                assignments=[
                    effective(a, p.duration_minutes, p.expected_rpe) for a in grouped[p.id]
                ],
            )
        )
    return output


def calendar(
    session: Session, team_id: UUID, day: date, period: Literal["week", "month"]
) -> dto.Calendar:
    start, end = calendar_range(day, period)
    local = cast(func.timezone(Plan.timezone, Plan.session_at), Date)
    # Retain an indexable UTC range before the exact venue-local date filter.
    if start.year == 1 or end.year == 9999:
        raise HTTPException(422)
    plans = session.scalars(
        select(Plan)
        .where(
            Plan.team_id == team_id,
            Plan.session_at >= start - timedelta(days=1),
            Plan.session_at < end + timedelta(days=1),
            local >= start,
            local < end,
        )
        .order_by(Plan.session_at, Plan.id)
    ).all()
    return dto.Calendar(start=start, until=end, items=views(session, plans))


def save(session: Session, data: dto.Create, plan: Plan | None = None) -> dto.SessionView:
    location = venue(session, data.team_id, data.venue_id)
    members(session, data.team_id, data.assignments)
    if plan is None:
        plan = Plan(team_id=data.team_id)
        session.add(plan)
    else:
        session.execute(delete(Link).where(Link.planned_session_id == plan.id))
    for key, value in data.model_dump(exclude={"assignments", "team_id"}).items():
        setattr(plan, key, value)
    plan.timezone = location.timezone
    session.flush()
    session.add_all([Link(planned_session_id=plan.id, **a.model_dump()) for a in data.assignments])
    session.flush()
    return views(session, [plan])[0]


def edit(session: Session, plan: Plan, data: dto.Edit) -> dto.SessionView:
    if plan.status in ("cancelled", "completed"):
        if data.status == plan.status:
            return views(session, [plan])[0]
        raise HTTPException(409)
    if data.status in ("cancelled", "completed"):
        if data.status == "completed" and (
            plan.status != "scheduled" or plan.session_at > datetime.now(UTC)
        ):
            raise HTTPException(409)
        plan.status = data.status
        session.flush()
        return views(session, [plan])[0]
    if plan.status == "scheduled" and data.status == "draft":
        raise HTTPException(409)
    original = views(session, [plan])[0]
    fields = original.model_dump(include=set(dto.Create.model_fields) - {"assignments"})
    fields["assignments"] = [
        a.model_dump(include=set(dto.Assignment.model_fields)) for a in original.assignments
    ]
    changes = data.model_dump(exclude_unset=True)
    # Retrying an identical edit must not recreate links and alert the squad twice.
    if all(fields[key] == value for key, value in changes.items()):
        return original
    fields.update(changes)
    try:
        updated = dto.Create.model_validate(fields)
    except ValidationError as exc:
        raise HTTPException(422) from exc
    return save(session, updated, plan)
