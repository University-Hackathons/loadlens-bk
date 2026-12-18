from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from statistics import mean
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.modules.analytics.engine import DAY, LOOKBACK, Scope, calculate
from app.modules.analytics.schemas import DailyAnalytics
from app.modules.coach_risk import schemas as dto
from app.modules.coach_risk.models import CoachingAction
from app.modules.injuries import context as injuries
from app.modules.readiness.engine import evaluate
from app.modules.readiness.schemas import Assessment, Context, Status
from app.modules.readiness.service import Readiness
from app.modules.teams.models import Team
from app.modules.wellness_logs.schemas import Scores

RANK: dict[Status, int] = {"RED": 0, "AMBER": 1, "INSUFFICIENT_DATA": 2, "GREEN": 3}


@dataclass
class Result:
    athlete: dto.Athlete
    analytics: DailyAnalytics
    wellness: Scores | None
    trends: list[dto.Trend]

    def priority(self) -> tuple[int, bool, str, UUID]:
        return (
            RANK[self.athlete.readiness.status],
            self.athlete.acknowledged,
            self.athlete.display_name.casefold(),
            self.athlete.athlete_id,
        )


def flag_key(assessment: Assessment, joined: datetime) -> str:
    # A refresh or historical reconstruction alone must not reopen a flag.
    evidence = assessment.model_dump_json(
        exclude={"assessed_at", "valid_until", "historical", "limitations"}
    )
    return sha256(f"{joined.astimezone(UTC)}:{evidence}".encode()).hexdigest()


def observations(
    session: Session, team_id: UUID, ids: list[UUID], first: date, last: date
) -> tuple[
    dict[UUID, dict[date, list[int]]], dict[UUID, set[date]], dict[UUID, dict[date, Scores]]
]:
    """Load all matching athletes in three queries through the restricted coach views."""
    params = {
        "team": team_id,
        "ids": ids,
        "last": last,
        "first": first - (28 + LOOKBACK) * DAY,
    }
    # EWMA needs the entire uninterrupted run. Fetch daily groups, never notes or sync keys.
    training: dict[UUID, dict[date, list[int]]] = defaultdict(dict)
    for row in session.execute(
        text("""
        SELECT l.athlete_id,timezone(m.timezone,l.session_at)::date AS day,
               array_agg(l.session_load) AS loads
        FROM loadlens.coach_training_logs l JOIN loadlens.analytics_members m
          ON l.team_id=m.team_id AND l.athlete_id=m.athlete_id
        WHERE l.team_id=:team AND l.athlete_id=ANY(:ids)
          AND timezone(m.timezone,l.session_at)::date<=:last
        GROUP BY 1,2
    """),
        params,
    ):
        training[row.athlete_id][row.day] = row.loads
    rest: dict[UUID, set[date]] = defaultdict(set)
    for row in session.execute(
        text("""SELECT athlete_id,day FROM loadlens.coach_rest_days
        WHERE shared_team_id=:team AND athlete_id=ANY(:ids) AND day<=:last"""),
        params,
    ):
        rest[row.athlete_id].add(row.day)
    wellness: dict[UUID, dict[date, Scores]] = defaultdict(dict)
    for row in session.execute(
        text("""
        SELECT athlete_id,wellness_date,sleep_quality,muscle_soreness,fatigue,stress,mood
        FROM loadlens.coach_wellness_logs WHERE shared_team_id=:team AND athlete_id=ANY(:ids)
        AND wellness_date BETWEEN :first AND :last
    """),
        params,
    ):
        wellness[row.athlete_id][row.wellness_date] = Scores.model_validate(
            row, from_attributes=True
        )

    return training, rest, wellness


def roster(
    session: Session,
    team: Team,
    engine: Readiness,
    day: date | None,
    athlete_id: UUID | None = None,
    name: str = "",
) -> tuple[int, list[Result]]:
    members = session.execute(
        text("""
        SELECT r.athlete_id AS id, r.display_name AS name,m.timezone,m.updated_at
        FROM loadlens.team_roster(:team) r
        LEFT JOIN loadlens.analytics_members m ON m.team_id=:team AND m.athlete_id=r.athlete_id
        WHERE r.status='active' AND (CAST(:id AS uuid) IS NULL OR r.athlete_id=:id)
    """),
        {"team": team.id, "id": athlete_id},
    ).all()
    eligible = [m for m in members if m.timezone is not None]
    now = datetime.now(UTC)
    today = {m.id: now.astimezone(ZoneInfo(m.timezone)).date() for m in eligible}
    if day and (
        day <= date.min + (28 + LOOKBACK) * DAY or day > min(today.values(), default=now.date())
    ):
        raise HTTPException(422)
    term = name.strip().casefold()
    active = [m for m in eligible if term in m.name.casefold()]
    if not active:
        return len(members), []
    ids = [m.id for m in active]
    last = day or max(today.values())
    training, rest, wellness = observations(session, team.id, ids, day or min(today.values()), last)
    pain = injuries.active(session, ids, team.id) if day is None or day in today.values() else {}
    results = []
    flags = {}
    for m in active:
        scope = Scope(m.id, m.timezone, today[m.id], team.id)
        target = day or scope.today
        days = {
            p.day: p
            for p in calculate(
                scope, target - 28 * DAY, target + DAY, training[m.id], rest[m.id], wellness[m.id]
            )
        }
        context = engine.provider(session, scope, target, target + DAY).get(target, Context())
        if target == scope.today:
            context = injuries.merge(context, pain.get(m.id))
        assessment = evaluate(scope, target, days, engine.rules, context, now)
        quality = assessment.data_completeness
        state = days[target].data_quality.training_state
        compliance = dto.Compliance(
            training_percent=quality.training_percent,
            wellness_percent=quality.wellness_percent,
            check_in="shared" if quality.today_wellness else "missing_or_private",
            training="missing_or_private" if state == "missing" else state,
            missing_training_days_28d=quality.training_required - quality.training_days,
        )
        key = flag_key(assessment, m.updated_at) if assessment.status in ("RED", "AMBER") else None
        athlete = dto.Athlete(
            athlete_id=m.id,
            display_name=m.name,
            readiness=assessment,
            compliance=compliance,
            flag_id=key,
        )
        if key:
            flags[key] = athlete
        trends = (
            [dto.Trend.model_validate(days[target - i * DAY]) for i in range(13, -1, -1)]
            if athlete_id
            else []
        )
        results.append(Result(athlete, days[target], wellness[m.id].get(target), trends))
    if flags:
        for event in session.execute(
            select(CoachingAction.flag_id, CoachingAction.kind, CoachingAction.athlete_id).where(
                CoachingAction.team_id == team.id,
                CoachingAction.coach_id == team.owner_id,
                CoachingAction.flag_id.in_(flags.keys()),
            )
        ):
            flag = flags[event.flag_id]
            if event.athlete_id == flag.athlete_id:
                flag.reviewed = True
                if event.kind == "acknowledge":
                    flag.acknowledged = True
    return len(members), sorted(results, key=Result.priority)


def single(
    session: Session, team: Team, engine: Readiness, athlete_id: UUID, day: date | None
) -> Result:
    _, rows = roster(session, team, engine, day, athlete_id)
    if not rows:
        raise HTTPException(404)
    return rows[0]


def summary(team: Team, size: int, rows: list[Result]) -> dto.Counts:
    counts: dict[Status, int] = dict.fromkeys(RANK, 0)
    for r in rows:
        counts[r.athlete.readiness.status] += 1
    coverage = [r.athlete.readiness.data_completeness for r in rows]
    return dto.Counts(
        team=dto.Team.model_validate(team),
        squad_size=size,
        total=len(rows),
        counts=counts,
        unacknowledged_flags=sum(
            r.athlete.flag_id is not None and not r.athlete.acknowledged for r in rows
        ),
        missing_or_private_check_ins=sum(not c.today_wellness for c in coverage),
        missing_or_private_training=sum(
            r.athlete.compliance.training == "missing_or_private" for r in rows
        ),
        training_percent=mean(c.training_percent for c in coverage) if rows else None,
        wellness_percent=mean(c.wellness_percent for c in coverage) if rows else None,
    )


def actions(
    session: Session, team: Team, athlete_id: UUID, limit: int, offset: int
) -> list[dto.CoachingRecord]:
    records = session.scalars(
        select(CoachingAction)
        .where(
            CoachingAction.team_id == team.id,
            CoachingAction.athlete_id == athlete_id,
            CoachingAction.coach_id == team.owner_id,
        )
        .order_by(CoachingAction.recorded_at.desc(), CoachingAction.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return [dto.CoachingRecord.model_validate(r) for r in records]


def flag_event(
    team: Team,
    session: Session,
    engine: Readiness,
    athlete_id: UUID,
    data: dto.FlagInput,
    kind: Literal["review", "acknowledge"],
) -> dto.CoachingRecord:
    current = single(session, team, engine, athlete_id, data.day)
    if data.flag_id != current.athlete.flag_id:
        raise HTTPException(409)
    # The owner lock serializes retries. A unique constraint also protects the event key.
    row = session.scalar(
        select(CoachingAction).where(
            CoachingAction.team_id == team.id,
            CoachingAction.coach_id == team.owner_id,
            CoachingAction.athlete_id == athlete_id,
            CoachingAction.flag_id == data.flag_id,
            CoachingAction.kind == kind,
        )
    )
    if row is None:
        row = CoachingAction(
            team_id=team.id,
            coach_id=team.owner_id,
            athlete_id=athlete_id,
            kind=kind,
            **data.model_dump(),
        )
        session.add(row)
        session.flush()
    return dto.CoachingRecord.model_validate(row)


def record(
    team: Team, session: Session, athlete_id: UUID, data: dto.CoachingInput
) -> dto.CoachingRecord:
    row = CoachingAction(
        team_id=team.id, coach_id=team.owner_id, athlete_id=athlete_id, **data.model_dump()
    )
    session.add(row)
    session.flush()
    return dto.CoachingRecord.model_validate(row)
