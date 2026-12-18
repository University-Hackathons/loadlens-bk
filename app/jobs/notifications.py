"""One bounded scheduler tick. Invoke externally, independently of HTTP processes."""

import argparse
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.dependencies.authorization import active_profile
from app.core.config import MigrationSettings, Settings
from app.db.session import Database
from app.integrations.fcm import Firebase
from app.modules.accounts.models import Profile
from app.modules.analytics.engine import DAY, LOOKBACK
from app.modules.analytics.service import personal_scope, snapshots
from app.modules.coach_risk.service import roster
from app.modules.notifications.delivery import deliver
from app.modules.notifications.models import JobRun, Notification, Preferences
from app.modules.readiness.service import Readiness, policy
from app.modules.teams.models import Team


def due(now: datetime, zone: str, role: str, hour: int) -> dict[str, str]:
    local = now.astimezone(ZoneInfo(zone))
    day = local.date()
    tick = str(int(now.timestamp()) // 900)
    if role == "coach":
        monday = day - day.weekday() * DAY
        jobs = {"flags": tick}
        if day > monday or local.hour >= 8:
            jobs["weekly"] = str(monday)
        return jobs
    jobs = {"training": tick}
    if local.hour >= 1:
        jobs["nightly"] = str(day)
    if local.hour >= hour:
        jobs["wellness"] = str(day)
    return jobs


def emit(session: Session, uid: UUID, kind: str, key: str, **fields: object) -> None:
    session.execute(
        insert(Notification)
        .values(user_id=uid, kind=kind, event_key=f"{kind}:{key}", **fields)
        .on_conflict_do_nothing()
    )


def training(session: Session, uid: UUID, now: datetime) -> None:
    plans = session.execute(
        text("""
        SELECT p.id,p.team_id FROM loadlens.planned_sessions p
        JOIN loadlens.athlete_session_assignments a ON a.planned_session_id=p.id
        JOIN loadlens.team_memberships m ON m.team_id=p.team_id AND m.athlete_id=a.athlete_id
        JOIN loadlens.teams t ON t.id=p.team_id
        WHERE a.athlete_id=:uid AND m.status='active' AND m.updated_at<=a.assigned_at
          AND t.archived_at IS NULL AND p.status IN ('scheduled','completed')
          AND p.session_at + make_interval(mins=>coalesce(a.duration_minutes,p.duration_minutes))
            BETWEEN :since AND :until
          AND NOT EXISTS(SELECT FROM loadlens.training_logs l
            WHERE l.athlete_id=:uid AND l.planned_session_id=p.id)
    """),
        {"uid": uid, "since": now - DAY, "until": now - timedelta(minutes=30)},
    )
    for plan in plans:
        emit(session, uid, "training_reminder", str(plan.id), team_id=plan.team_id, plan_id=plan.id)


def coach_jobs(
    session: Session, db: Database, actor: Profile, engine: Readiness, job: str, slot: str
) -> None:
    # All coach evidence is queried as the restricted recipient, including grant checks.
    with db.session(actor.id) as scoped:
        teams = scoped.scalars(
            select(Team).where(Team.owner_id == actor.id, Team.archived_at.is_(None))
        )
        for team in teams:
            if job == "weekly":
                end = date.fromisoformat(slot)
                start = end - 7 * DAY
                count = scoped.scalar(
                    text("""SELECT count(*) FROM loadlens.coach_training_logs
                    WHERE team_id=:team AND timezone(:zone,session_at)::date>=:start
                    AND timezone(:zone,session_at)::date<:end"""),
                    {"team": team.id, "zone": actor.timezone, "start": start, "end": end},
                )
                emit(
                    session,
                    actor.id,
                    "weekly_summary",
                    f"{team.id}:{slot}",
                    team_id=team.id,
                    local_day=start,
                    session_count=count,
                )
                continue
            _, rows = roster(scoped, team, engine, None)
            for row in rows:
                person = row.athlete
                if person.readiness.status != "RED" or person.acknowledged:
                    continue
                event = None
                if person.readiness.metrics.active_pain:
                    event = scoped.scalar(
                        text("""SELECT e.id FROM loadlens.injury_notification_events e
                        JOIN loadlens.injury_reports r ON r.id=e.report_id
                        WHERE r.athlete_id=:uid AND r.team_id=:team AND e.kind='shared'
                        ORDER BY e.created_at DESC LIMIT 1"""),
                        {"uid": person.athlete_id, "team": team.id},
                    )
                    if not event:
                        continue
                emit(
                    session,
                    actor.id,
                    "red_flag",
                    f"{team.id}:{person.athlete_id}:{person.flag_id}",
                    team_id=team.id,
                    member_id=person.athlete_id,
                    event_id=event,
                    local_day=person.readiness.day,
                )


def process(
    session: Session, db: Database, engine: Readiness, actor: Profile, now: datetime
) -> None:
    session.execute(
        text("SELECT set_config('loadlens.actor_id',:uid,true)"), {"uid": str(actor.id)}
    )
    prefs = session.get(Preferences, actor.id)
    for job, slot in due(
        now, actor.timezone, actor.role, prefs.wellness_hour if prefs else 8
    ).items():
        if job != "nightly" and prefs and not prefs.enabled:
            continue
        claimed = session.scalar(
            insert(JobRun)
            .values(user_id=actor.id, job=job, slot=slot)
            .on_conflict_do_nothing()
            .returning(JobRun.slot)
        )
        if not claimed:
            continue
        if job == "nightly":
            scope = personal_scope(actor)
            snapshots(session, scope, scope.today - LOOKBACK * DAY, scope.today + DAY, refresh=True)
            session.flush()
            engine.assess(session, scope, scope.today - DAY, scope.today + DAY, force=True)
        elif job == "wellness":
            day = date.fromisoformat(slot)
            if not session.scalar(
                text("""SELECT EXISTS(SELECT FROM loadlens.wellness_logs
                WHERE athlete_id=:uid AND wellness_date=:day)"""),
                {"uid": actor.id, "day": day},
            ):
                emit(session, actor.id, "wellness_reminder", slot, local_day=day)
        elif job == "training":
            training(session, actor.id, now)
        else:
            coach_jobs(session, db, actor, engine, job, slot)


def schedule(operator: Engine, db: Database, engine: Readiness, now: datetime) -> None:
    from fastapi import HTTPException

    with Session(operator) as session, session.begin():
        session.execute(
            text("DELETE FROM loadlens.notification_jobs WHERE created_at<now()-interval '10 days'")
        )
        ids = session.scalars(
            select(Profile.id).where(
                Profile.role.in_(("coach", "athlete")),
                Profile.status == "active",
                Profile.deletion_requested_at.is_(None),
            )
        ).all()
    failures = 0
    for uid in ids:
        try:
            with Session(operator) as session, session.begin():
                actor = session.get(
                    Profile, uid, with_for_update={"key_share": True, "skip_locked": True}
                )
                if (
                    not actor
                    or actor.deletion_requested_at
                    or actor.role not in ("athlete", "coach")
                ):
                    continue
                try:
                    active_profile(actor, session)
                except HTTPException:
                    continue
                process(session, db, engine, actor, now)
        except Exception:
            # Roll back this recipient's receipts. Retry independently on the next tick.
            failures += 1
    if failures:
        raise RuntimeError(f"{failures} notification schedules failed. Retry next tick.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=("schedule", "deliver"))
    args = parser.parse_args()
    settings = Settings()
    db = Database(settings)
    operator = create_engine(MigrationSettings().connection_url(), hide_parameters=True)
    try:
        if args.job == "schedule":
            schedule(operator, db, Readiness(policy(settings)), datetime.now(UTC))
        else:
            config = PushSettings()
            with httpx.Client(timeout=5, trust_env=False) as client:
                deliver(operator, db, Firebase(client, config.fcm_credentials_file))
    finally:
        db.engine.dispose()
        operator.dispose()


class PushSettings(MigrationSettings):
    fcm_credentials_file: Path


if __name__ == "__main__":
    main()
