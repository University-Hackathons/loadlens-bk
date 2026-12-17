from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from app.modules.analytics import calculations as calc
from app.modules.analytics.schemas import DailyAnalytics, Quality
from app.modules.wellness_logs.schemas import Scores, normalize

DAY = timedelta(days=1)
LOOKBACK = calc.WEEK + calc.CHRONIC - 1


@dataclass(frozen=True)
class Scope:
    athlete_id: UUID
    timezone: str
    today: date
    team_id: UUID | None = None


def calculate(
    scope: Scope,
    start: date,
    until: date,
    training: dict[date, list[int]],
    rest: set[date],
    wellness: dict[date, Scores],
) -> Iterator[DailyAnalytics]:
    # Look behind the output range through the entire uninterrupted training run.
    # Avoid allocating every date between widely separated historical observations.
    first = start
    while first > date.min and (first - DAY in training or first - DAY in rest):
        first -= DAY
    first = min(first, start - LOOKBACK * DAY)
    days = [first + i * DAY for i in range((until - first).days)]
    loads = [calc.daily_load(training.get(d, []), rest=d in rest) for d in days]
    values = [x.value for x in loads]
    acute = calc.acute_ewma(values)
    chronic = calc.chronic_ewma(values)
    scores = [calc.wellness_score(wellness.get(d)) for d in days]
    ratings = [x.value for x in scores]
    run = 0
    for i, day in enumerate(days):
        run = 0 if values[i] is None else run + 1
        if day < start:
            continue
        week = values[i + 1 - calc.WEEK : i + 1]
        recent = ratings[i - LOOKBACK : i + 1]
        yield DailyAnalytics(
            athlete_id=scope.athlete_id,
            team_id=scope.team_id,
            day=day,
            timezone=scope.timezone,
            daily_load=loads[i],
            weekly_load=calc.weekly_load(week),
            acute_ewma=acute[i],
            chronic_ewma=chronic[i],
            acwr=calc.acwr(acute[i], chronic[i]),
            monotony=calc.monotony(week),
            strain=calc.strain(week),
            wellness=normalize(wellness[day]) if day in wellness else None,
            wellness_score=scores[i],
            wellness_mean_7d=calc.wellness_mean(recent),
            wellness_trend=calc.wellness_trend(recent),
            wellness_baseline_difference=calc.baseline_difference(recent),
            training_completeness=calc.completeness(week),
            wellness_completeness=calc.completeness(recent),
            data_quality=Quality(
                training_state="training"
                if day in training
                else "rest"
                if day in rest
                else "missing",
                session_count=len(training.get(day, [])),
                consecutive_training_days=run,
                missing_training_days_7d=week.count(None),
                missing_wellness_days_7d=recent[-calc.WEEK :].count(None),
                provisional=day == scope.today,
            ),
        )
