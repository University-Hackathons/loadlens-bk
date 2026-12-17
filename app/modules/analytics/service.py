from datetime import date
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Date, cast, func, select, text
from sqlalchemy.orm import Session

from app.modules.accounts.models import Profile
from app.modules.analytics import schemas as dto
from app.modules.analytics.calculations import VERSION
from app.modules.analytics.engine import DAY, LOOKBACK, Scope, calculate
from app.modules.analytics.models import RestDay, Snapshot
from app.modules.training_logs.models import TrainingLog
from app.modules.training_logs.service import check_team, coach_logs
from app.modules.wellness_logs.models import WellnessLog
from app.modules.wellness_logs.schemas import Scores
from app.modules.wellness_logs.service import local_today, shared

MAX_DAYS = 366


def personal_scope(actor: Profile) -> Scope:
    return Scope(actor.id, actor.timezone, local_today(actor.timezone))


def coach_scope(session: Session, athlete_id: UUID, team_id: UUID) -> Scope:
    zone = session.scalar(
        text("""SELECT timezone FROM loadlens.analytics_members
            WHERE athlete_id=:athlete AND team_id=:team"""),
        {"athlete": athlete_id, "team": team_id},
    )
    if zone is None:
        raise HTTPException(404)
    return Scope(athlete_id, zone, local_today(zone), team_id)


def observations(
    session: Session, scope: Scope, start: date, until: date
) -> list[dto.DailyAnalytics]:
    team = scope.team_id
    athlete = scope.athlete_id
    logs = (coach_logs if team else TrainingLog.__table__).c
    scores = (shared if team else WellnessLog.__table__).c
    if team:
        rest = set(
            session.scalars(
                text("""SELECT day FROM loadlens.coach_rest_days
            WHERE athlete_id=:athlete AND shared_team_id=:team AND day<:until"""),
                {"athlete": athlete, "team": team, "until": until},
            )
        )
    else:
        rest = set(
            session.scalars(
                select(RestDay.day).where(RestDay.athlete_id == athlete, RestDay.day < until)
            )
        )
    local_day = cast(func.timezone(scope.timezone, logs.session_at), Date)
    sessions = select(local_day.label("day"), logs.session_load).where(
        logs.athlete_id == athlete, local_day < until
    )
    ratings = select(scores.wellness_date, *(scores[k] for k in Scores.model_fields)).where(
        scores.athlete_id == athlete,
        scores.wellness_date >= start - LOOKBACK * DAY,
        scores.wellness_date < until,
    )
    if team:
        sessions = sessions.where(logs.team_id == team)
        ratings = ratings.where(scores.shared_team_id == team)
    training: dict[date, list[int]] = {}
    for row in session.execute(sessions):
        training.setdefault(row.day, []).append(row.session_load)
    wellness = {
        row.wellness_date: Scores.model_validate(row, from_attributes=True)
        for row in session.execute(ratings)
    }
    return list(calculate(scope, start, until, training, rest, wellness))


def snapshots(
    session: Session, scope: Scope, start: date, until: date, *, refresh: bool = False
) -> list[dto.DailyAnalytics]:
    if (
        start <= date.min + LOOKBACK * DAY
        or until > scope.today + DAY
        or not 0 < (until - start).days <= MAX_DAYS
    ):
        raise HTTPException(422)
    # Coach access always reflects current sharing and membership, never personal caches.
    if scope.team_id:
        return observations(session, scope, start, until)
    cached = {
        row.day: row
        for row in session.scalars(
            select(Snapshot).where(
                Snapshot.athlete_id == scope.athlete_id,
                Snapshot.calculation_version == VERSION,
                Snapshot.day >= start,
                Snapshot.day < until,
            )
        )
    }
    dates = [start + i * DAY for i in range((until - start).days)]
    pending = [day for day in dates if refresh or day not in cached]
    if pending:
        for item in observations(session, scope, pending[0], pending[-1] + DAY):
            payload = item.model_dump(mode="json")
            existing = cached.get(item.day)
            if existing is None:
                row = Snapshot(
                    athlete_id=scope.athlete_id,
                    day=item.day,
                    calculation_version=VERSION,
                    payload=payload,
                )
                session.add(row)
                cached[item.day] = row
            elif refresh and existing.payload != payload:
                # Only the offline operator can repair a stored snapshot.
                existing.payload = payload
                existing.calculated_at = func.clock_timestamp()
    results = [dto.DailyAnalytics.model_validate(cached[day].payload) for day in dates]
    for item in results:
        item.data_quality.provisional = item.day == scope.today
    return results


def single(session: Session, scope: Scope, day: date | None) -> dto.DailyAnalytics:
    selected = day or scope.today
    if selected > scope.today:
        raise HTTPException(422)
    return snapshots(session, scope, selected, selected + DAY)[0]


def personal(session: Session, athlete: Profile, day: date | None) -> dto.DailyAnalytics:
    return single(session, personal_scope(athlete), day)


def team_snapshot(
    session: Session, athlete_id: UUID, team_id: UUID, day: date | None
) -> dto.DailyAnalytics:
    return single(session, coach_scope(session, athlete_id, team_id), day)


def history(
    session: Session,
    actor: Profile,
    start: date | None,
    until: date | None,
    athlete_id: UUID | None,
    team_id: UUID | None,
) -> dto.History:
    if actor.role == "coach" and athlete_id and team_id:
        scope = coach_scope(session, athlete_id, team_id)
    elif actor.role == "athlete" and athlete_id is None and team_id is None:
        scope = personal_scope(actor)
    else:
        raise HTTPException(422)
    end = until or scope.today + DAY
    if end <= date.min + 28 * DAY:
        raise HTTPException(422)
    return dto.History(
        today=scope.today, items=snapshots(session, scope, start or end - 28 * DAY, end)
    )


def confirm_rest(session: Session, athlete: Profile, data: dto.RestConfirmation) -> None:
    if data.day > local_today(athlete.timezone):
        raise HTTPException(422)
    check_team(session, data.shared_team_id)
    if session.scalar(
        select(TrainingLog.id)
        .where(
            TrainingLog.athlete_id == athlete.id,
            cast(func.timezone(athlete.timezone, TrainingLog.session_at), Date) == data.day,
        )
        .limit(1)
    ):
        raise HTTPException(409)
    existing = session.get(RestDay, (athlete.id, data.day))
    if existing:
        existing.shared_team_id = data.shared_team_id
        if data.shared_team_id:
            # Explicit confirmation can renew sharing after a new membership.
            existing.confirmed_at = func.clock_timestamp()
    else:
        session.add(RestDay(athlete_id=athlete.id, **data.model_dump()))


def remove_rest(session: Session, athlete: Profile, day: date) -> None:
    existing = session.get(RestDay, (athlete.id, day))
    if existing:
        session.delete(existing)
