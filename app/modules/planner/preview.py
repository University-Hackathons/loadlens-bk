"""Build a hypothetical series without touching training, history or snapshot tables."""

from collections import defaultdict
from datetime import UTC, date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.integrations.open_meteo import OpenMeteo
from app.modules.analytics.engine import DAY, Scope, calculate
from app.modules.coach_risk.service import observations
from app.modules.heat.engine import assess
from app.modules.heat.rules import Policies
from app.modules.heat.schemas import Plan
from app.modules.heat.service import select_hour
from app.modules.injuries import context as injuries
from app.modules.planner import schemas as dto
from app.modules.planner.service import effective, get, load, members, venue
from app.modules.readiness.engine import evaluate
from app.modules.readiness.schemas import Context
from app.modules.readiness.service import Readiness


def preview(
    session: Session, data: dto.Scenario, engine: Readiness, weather: OpenMeteo, policies: Policies
) -> dto.Preview:
    if data.replaces_id:
        existing = get(session, data.team_id, data.replaces_id)
        if existing.status not in ("scheduled", "draft"):
            raise HTTPException(409)
    location = venue(session, data.team_id, data.venue_id)
    zones = members(session, data.team_id, data.assignments)
    now = datetime.now(UTC)
    if data.session_at < now:
        raise HTTPException(422)
    plan = Plan(team_id=data.team_id, venue_id=data.venue_id, session_at=data.session_at)
    conditions = weather.get(location.latitude, location.longitude)
    at = datetime.now(UTC)
    heat = assess(
        select_hour(plan, location.timezone, conditions, at), policies.get(location.id), at
    )
    result = dto.Preview(
        estimated_load=load(data.duration_minutes, data.expected_rpe), heat=heat, athletes=[]
    )
    if not zones:
        return result
    today = {uid: now.astimezone(ZoneInfo(zone)).date() for uid, zone in zones.items()}
    training, rest, wellness = observations(
        session, data.team_id, list(zones), min(today.values()), max(today.values())
    )
    pending: dict[UUID, dict[date, list[int]]] = defaultdict(lambda: defaultdict(list))
    rows = session.execute(
        text("""
        SELECT athlete_id,session_at,minutes,rpe FROM loadlens.pending_plan_loads
        WHERE team_id=:team AND athlete_id=ANY(:ids) AND session_at BETWEEN :now AND :target
        AND id IS DISTINCT FROM CAST(:replace AS uuid)
    """),
        {
            "team": data.team_id,
            "ids": list(zones),
            "now": now,
            "target": data.session_at,
            "replace": data.replaces_id,
        },
    )
    for row in rows:
        day = row.session_at.astimezone(ZoneInfo(zones[row.athlete_id])).date()
        pending[row.athlete_id][day].append(load(row.minutes, row.rpe))
    pain = injuries.active(session, list(zones), data.team_id)
    for assignment in data.assignments:
        uid = assignment.athlete_id
        scope = Scope(uid, zones[uid], today[uid], data.team_id)
        start = scope.today
        end = data.session_at.astimezone(ZoneInfo(scope.timezone)).date()
        actual = {
            p.day: p
            for p in calculate(
                scope, start - 28 * DAY, start + DAY, training[uid], rest[uid], wellness[uid]
            )
        }
        context = engine.provider(session, scope, start, start + DAY).get(start, Context())
        context = injuries.merge(context, pain.get(uid))
        readiness = evaluate(scope, start, actual, engine.rules, context, now)
        item = effective(assignment, data.duration_minutes, data.expected_rpe)
        planned = pending[uid]
        other = sum(sum(values) for values in planned.values())
        planned[end].append(item.estimated_load)
        series = training[uid].copy()
        for day, loads in planned.items():
            series[day] = series.get(day, []) + loads
        projected = next(calculate(scope, end, end + DAY, series, rest[uid], wellness[uid]))
        projected.data_quality.provisional = True
        result.athletes.append(
            dto.Projection(
                assignment=item,
                current=actual[start],
                projected=projected,
                readiness=readiness,
                other_scheduled_load=other,
                rest_conflict=bool(rest[uid].intersection(planned)),
            )
        )
    return result
