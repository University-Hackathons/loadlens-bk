"""Synthetic v1. Inputs only. No thresholds or calculated scores live here."""

from datetime import UTC, date, datetime, time, timedelta
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from app.integrations.open_meteo import Weather
from app.modules.analytics.engine import DAY
from app.modules.heat.engine import assess
from app.modules.heat.schemas import Assessment, Hour, Plan
from app.modules.heat.service import select_hour
from app.modules.planner.schemas import Assignment, Scenario
from app.modules.sync.schemas import Batch, TrainingCreate
from app.modules.training_logs.schemas import CreateLog
from app.modules.wellness_logs.schemas import CheckIn

ZONE = "Asia/Colombo"
SPORTS = ("Cricket", "Athletics")
HANDLES = [f"coach{i:02}" for i in range(1, 3)] + [f"athlete{i:02}" for i in range(1, 21)]
DAYS = 63
LABEL = "Synthetic demo"


def key(name: str) -> UUID:
    return uuid5(NAMESPACE_URL, "urn:loadlens:synthetic:v1:" + name)


def at(day: date, hour: int = 0) -> datetime:
    return datetime.combine(day, time(hour), ZoneInfo(ZONE)).astimezone(UTC)


def plan_id(sport: str, day: date) -> UUID:
    return key(f"plan:{sport}:{day}")


def training(number: int, sport: str, anchor: date, ago: int) -> CreateLog | None:
    # Two rest days each week. The new joiner has only six completed days.
    if (number == 4 and ago > 6) or ago % 7 in (0, 4):
        return None
    day = anchor - ago * DAY
    minutes = (0, 65, 25, 45, 0, 70, 30)[ago % 7] + (number % 4) * 3
    rpe = 4 + number % 2
    if ago <= 7 and number in (2, 3, 12, 13):
        minutes += 45 if number % 2 == 0 else 70
        rpe = 7 if number % 2 == 0 else 9
    if number in (8, 18) and ago <= 7:
        minutes //= 2
    return CreateLog(
        team_id=key(sport),
        planned_session_id=plan_id(sport, day),
        session_at=at(day, 15),
        activity="practice",
        duration_minutes=minutes,
        rpe=rpe,
        notes=LABEL,
        idempotency_id=key(f"training:{number}:{day}"),
    )


def wellness(number: int, sport: str, anchor: date, ago: int) -> CheckIn | None:
    if (number == 4 and ago > 6) or (number in (5, 15) and ago in (0, 1, 3, 5, 8, 13)):
        return None
    day = anchor - ago * DAY
    rating = 4 if (number + ago) % 4 else 5
    if number in (3, 13) and ago == 0:
        rating = 1
    elif number in (7, 17) and ago <= 2:
        rating = 3
    return CheckIn.model_validate(
        dict(
            wellness_date=str(day),
            shared_team_id=key(sport),
            sleep_quality=rating,
            mood=rating,
            stress=6 - rating,
            fatigue=6 - rating,
            muscle_soreness=6 - rating,
            notes=LABEL,
            idempotency_id=key(f"wellness:{number}:{day}"),
        )
    )


def scenario(sport: str, day: date, players: list[UUID]) -> Scenario:
    return Scenario(
        team_id=key(sport),
        venue_id=key("venue:" + sport),
        title=f"{LABEL} · {sport} practice",
        activity="practice",
        session_at=at(day, 15),
        duration_minutes=60,
        expected_rpe=5,
        replaces_id=plan_id(sport, day),
        assignments=[
            Assignment(
                athlete_id=uid,
                duration_minutes=35 if i == 0 else None,
                expected_rpe=3 if i == 0 else None,
            )
            for i, uid in enumerate(players)
        ],
    )


def heat(proposal: Scenario, now: datetime, failure: bool) -> Assessment:
    plan = Plan(
        team_id=proposal.team_id, venue_id=proposal.venue_id, session_at=proposal.session_at
    )
    hour = Hour(
        time=plan.session_at.replace(minute=0),
        temperature_c=37,
        relative_humidity_percent=68,
        shortwave_radiation_w_m2=815,
        wind_speed_m_s=1.2,
    )
    data = (
        Weather(issue="heat.provider_unavailable")
        if failure
        else Weather(hours=(hour,), fetched_at=now, expires_at=now + timedelta(minutes=15))
    )
    forecast = select_hour(plan, ZONE, data, now)
    forecast.provider = "Synthetic demo"
    result = assess(forecast, None, now)
    result.id = key(f"heat:{proposal.replaces_id}:{failure}")
    return result


def offline(uid: UUID, anchor: date) -> Batch:
    # A second session on a training day, kept out of the database until submitted.
    record = TrainingCreate(
        kind="training",
        operation="create",
        client_timestamp=at(anchor - DAY, 19),
        data=CreateLog(
            idempotency_id=key(f"offline:{anchor}"),
            session_at=at(anchor - DAY, 18),
            team_id=key(SPORTS[0]),
            activity="recovery",
            duration_minutes=15,
            rpe=2,
            notes=LABEL,
        ),
    )
    return Batch(account_id=uid, records=[record])
