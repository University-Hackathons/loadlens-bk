"""Populate a dedicated, empty demo database using verified Supabase identities."""

import argparse
from datetime import date, datetime, time, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr
from sqlalchemy import Connection, create_engine, text

from app.core.config import MigrationSettings


class PresentationSettings(MigrationSettings):
    # The separate five-account UI walkthrough has no reset operation.
    migration_database_url: SecretStr = Field(validation_alias="DEMO_DATABASE_URL")
    loadlens_demo: bool = False


COLOMBO = ZoneInfo("Asia/Colombo")
ROLES = (
    ("athlete", "Asha Demo", "active"),
    ("athlete", "Nila Demo", "active"),
    ("coach", "Coach Demo", "active"),
    ("admin", "Admin Demo", "active"),
    ("athlete", "Coach Applicant Demo", "pending_coach"),
)


def seed(connection: Connection, identities: list[UUID], today: date) -> None:
    if len(identities) != len(ROLES) or len(set(identities)) != len(ROLES):
        raise ValueError("Provide five distinct Supabase user IDs")
    connection.execute(text("LOCK TABLE loadlens.profiles IN SHARE ROW EXCLUSIVE MODE"))
    if connection.scalar(text("SELECT EXISTS(SELECT 1 FROM loadlens.profiles)")):
        raise ValueError("Seed requires an empty LoadLens database")
    for uid, (role, name, status) in zip(identities, ROLES, strict=True):
        connection.execute(
            text("""INSERT INTO loadlens.profiles(id,display_name,role,status,minor)
                    VALUES(:uid,:name,:role,:status,false)"""),
            {"uid": uid, "name": name, "role": role, "status": status},
        )
        connection.execute(
            text("INSERT INTO loadlens.consents(profile_id,kind,version) VALUES(:uid,'self','v1')"),
            {"uid": uid},
        )
    athlete, sparse, coach, *_ = identities
    team, venue, plan = uuid4(), uuid4(), uuid4()
    for tid, name in ((team, "Demo Falcons"), (uuid4(), "Demo Tigers (empty)")):
        connection.execute(
            text("""INSERT INTO loadlens.teams
                    (id,owner_id,name,sport,institution,description,athlete_limit)
                    VALUES(:id,:coach,:name,'Other','Demo Academy','Demonstration squad',25)"""),
            {"id": tid, "coach": coach, "name": name},
        )
    connection.execute(
        text("""INSERT INTO loadlens.training_venues(id,team_id,name,latitude,longitude,timezone)
                VALUES(:venue,:team,'Colombo Demo Ground',6.9271,79.8612,'Asia/Colombo')"""),
        {"venue": venue, "team": team},
    )
    for uid in (athlete, sparse):
        connection.execute(
            text("""INSERT INTO loadlens.team_memberships(team_id,athlete_id,status)
                    VALUES(:team,:uid,'active')"""),
            {"team": team, "uid": uid},
        )
    for days_ago in range(1, 43):
        day = today - timedelta(days=days_ago)
        when = datetime.combine(day, time(16), COLOMBO)
        if days_ago % 3 != 0:
            connection.execute(
                text("""INSERT INTO loadlens.training_logs
                        (id,athlete_id,team_id,session_at,activity,duration_minutes,rpe,
                         idempotency_id,submission_hash)
                        VALUES(:id,:uid,:team,:when,'practice',:minutes,:effort,:submission,'seed')"""),
                {
                    "id": uuid4(),
                    "uid": athlete,
                    "team": team,
                    "when": when,
                    "minutes": 65 if days_ago < 6 else 30 + days_ago % 4 * 5,
                    "effort": 7 if days_ago < 6 else 3 + days_ago % 3,
                    "submission": uuid4(),
                },
            )
        elif days_ago % 6 == 0:
            connection.execute(
                text("""INSERT INTO loadlens.rest_days(athlete_id,day,shared_team_id)
                        VALUES(:uid,:day,:team)"""),
                {"uid": athlete, "day": day, "team": team},
            )
        rating = 2 if days_ago < 4 else 4
        connection.execute(
            text("""INSERT INTO loadlens.wellness_logs
                    (id,athlete_id,wellness_date,sleep_quality,muscle_soreness,fatigue,stress,
                     mood,shared_team_id,idempotency_id)
                    VALUES(:id,:uid,:day,:rating,6-:rating,6-:rating,6-:rating,:rating,:team,:submission)"""),
            {
                "id": uuid4(),
                "uid": athlete,
                "team": team,
                "day": day,
                "rating": rating,
                "submission": uuid4(),
            },
        )
    upcoming = datetime.combine(today + timedelta(days=1), time(16), COLOMBO)
    connection.execute(
        text("""INSERT INTO loadlens.planned_sessions
                (id,team_id,venue_id,title,session_at,duration_minutes,expected_rpe)
                VALUES(:plan,:team,:venue,'Demo afternoon practice',:upcoming,50,5)"""),
        {"plan": plan, "team": team, "venue": venue, "upcoming": upcoming},
    )
    connection.execute(
        text("""INSERT INTO loadlens.athlete_session_assignments(planned_session_id,athlete_id)
                VALUES(:plan,:uid)"""),
        {"plan": plan, "uid": athlete},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("athlete", "sparse_athlete", "coach", "admin", "applicant"):
        parser.add_argument(name, type=UUID)
    parser.add_argument("--confirm-dedicated-demo", action="store_true", required=True)
    args = parser.parse_args()
    settings = PresentationSettings()
    if settings.app_env != "development" or not settings.loadlens_demo:
        parser.error("Demo seeding requires APP_ENV=development and LOADLENS_DEMO=1")
    engine = create_engine(settings.connection_url(), hide_parameters=True)
    try:
        with engine.begin() as connection:
            seed(
                connection,
                [args.athlete, args.sparse_athlete, args.coach, args.admin, args.applicant],
                datetime.now(COLOMBO).date(),
            )
    finally:
        engine.dispose()
    print("Seeded the dedicated LoadLens demonstration database.")


if __name__ == "__main__":
    main()
