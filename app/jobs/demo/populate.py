"""Generate a closed set of fictional adult training accounts in one transaction."""

from datetime import date, timedelta
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.jobs.demo.scenarios import (
    DAYS,
    HANDLES,
    LABEL,
    SPORTS,
    ZONE,
    at,
    heat,
    key,
    plan_id,
    scenario,
    training,
    wellness,
)
from app.jobs.notifications import generate_week
from app.modules.accounts.models import Consent, Profile
from app.modules.admin.models import Institution, InstitutionTeam
from app.modules.analytics.calculations import VERSION
from app.modules.analytics.engine import DAY, Scope
from app.modules.analytics.models import RestDay
from app.modules.analytics.service import snapshots
from app.modules.heat.models import HeatAssessment
from app.modules.injuries import context
from app.modules.injuries.models import (
    InjuryEvent,
    InjuryReport,
    InjuryReportUpdate,
    PrivateDescription,
)
from app.modules.notifications.models import Notification
from app.modules.planner.models import AthleteSessionAssignment, PlannedSession
from app.modules.readiness.demo import DEFAULTS
from app.modules.readiness.engine import evaluate
from app.modules.readiness.models import ReadinessSnapshot
from app.modules.readiness.rules import demonstration
from app.modules.readiness.schemas import Context
from app.modules.teams.models import Membership, Team, Venue
from app.modules.training_logs.models import TrainingLog
from app.modules.wellness_logs.models import WellnessLog, WellnessSubmission

SCHOOL = "Synthetic Demo Academy"
RULES = demonstration(DEFAULTS)


def as_actor(session: Session, uid: UUID) -> None:
    session.execute(text("SELECT set_config('loadlens.actor_id',:id,true)"), {"id": str(uid)})


def squad(session: Session, coach: UUID, sport: str, players: list[UUID], anchor: date) -> None:
    as_actor(session, coach)
    tid = key(sport)
    session.add(
        Team(
            id=tid,
            owner_id=coach,
            name=f"{LABEL} · {sport}",
            sport=sport,
            description="Fictional data · unvalidated demonstration rules",
            institution=SCHOOL,
            athlete_limit=25,
        )
    )
    session.flush()
    session.add(InstitutionTeam(team_id=tid, institution_id=key(SCHOOL)))
    session.add(
        Venue(
            id=key("venue:" + sport),
            team_id=tid,
            name=f"{LABEL} · {sport} ground",
            latitude=6.92,
            longitude=79.86,
            timezone=ZONE,
        )
    )
    for uid in players:
        joined = anchor - (7 if uid == players[3] and sport == SPORTS[0] else DAYS + 1) * DAY
        session.add(Membership(team_id=tid, athlete_id=uid, status="active", updated_at=at(joined)))
    session.flush()
    # A completed assignment on each training day gives reports real denominators.
    for ago in [i for i in range(1, DAYS + 1) if i % 7 not in (0, 4)] + [-1, -3]:
        day = anchor - ago * DAY
        eligible = players
        if sport == SPORTS[0] and ago > 6:
            eligible = [uid for i, uid in enumerate(players) if i != 3]
        proposal = scenario(sport, day, eligible)
        pid = plan_id(sport, day)
        session.add(
            PlannedSession(
                id=pid,
                **proposal.model_dump(exclude={"assignments", "replaces_id"}),
                timezone=ZONE,
                status="completed" if ago > 0 else "scheduled",
            )
        )
        session.flush()
        for item in proposal.assignments:
            session.add(
                AthleteSessionAssignment(
                    planned_session_id=pid, **item.model_dump(), assigned_at=at(min(day, anchor))
                )
            )
        if ago < 0:
            result = heat(proposal, at(anchor) - timedelta(minutes=-ago), failure=ago == -3)
            session.add(
                HeatAssessment(
                    id=result.id,
                    venue_id=proposal.venue_id,
                    assessed_at=result.assessed_at,
                    payload=result.model_dump(mode="json", exclude={"explanation"}),
                )
            )
    session.flush()


def history(session: Session, number: int, uid: UUID, sport: str, anchor: date) -> None:
    as_actor(session, uid)
    for ago in range(6 if number == 4 else DAYS, -1, -1):
        day = anchor - ago * DAY
        stamp = at(day, 0 if ago == 0 else 7)
        check = wellness(number, sport, anchor, ago)
        if check:
            session.add(
                WellnessLog(
                    **check.model_dump(),
                    athlete_id=uid,
                    id=key(f"check:{number}:{day}"),
                    created_at=stamp,
                    updated_at=stamp,
                )
            )
            session.add(
                WellnessSubmission(
                    athlete_id=uid,
                    wellness_date=day,
                    idempotency_id=check.idempotency_id,
                    digest=sha256(check.model_dump_json().encode()).hexdigest(),
                )
            )
        if ago == 0:
            continue
        log = training(number, sport, anchor, ago)
        if not log:
            session.add(
                RestDay(athlete_id=uid, day=day, shared_team_id=key(sport), confirmed_at=stamp)
            )
        else:
            session.add(
                TrainingLog(
                    **log.model_dump(),
                    id=key(f"log:{number}:{day}"),
                    athlete_id=uid,
                    created_at=at(day, 18),
                    updated_at=at(day, 18),
                    submission_hash=sha256(log.model_dump_json().encode()).hexdigest(),
                )
            )
    session.flush()


def pain(session: Session, uid: UUID, coach: UUID | None, sport: str, anchor: date) -> None:
    rid = key(f"pain:{sport}")
    shared = key("share:" + sport) if coach else None
    stamp = at(anchor - DAY, 18)
    session.add(
        InjuryReport(
            id=rid,
            athlete_id=uid,
            team_id=key(sport),
            coach_id=coach,
            share_id=shared,
            shared_at=stamp if coach else None,
            report_date=anchor - DAY,
            onset_date=anchor - DAY,
            body_area="knee",
            pain_severity=4,
            status="active",
            consent_version="injury-v1",
            created_at=stamp,
            updated_at=stamp,
            expires_at=stamp + 90 * DAY,
        )
    )
    session.flush()
    session.add(PrivateDescription(report_id=rid, description=f"{LABEL} · fictional discomfort"))
    session.add(
        InjuryReportUpdate(
            id=key("created:" + sport),
            report_id=rid,
            actor_id=uid,
            kind="created",
            created_at=stamp,
        )
    )
    if coach and shared:
        session.add(
            InjuryReportUpdate(
                id=key("shared:" + sport),
                report_id=rid,
                actor_id=uid,
                kind="shared",
                share_id=shared,
                created_at=stamp,
            )
        )
        session.add(
            InjuryEvent(
                id=key("event:" + sport),
                report_id=rid,
                recipient_id=coach,
                share_id=shared,
                kind="shared",
                created_at=stamp,
            )
        )
    session.flush()


def derive(session: Session, uid: UUID, anchor: date) -> None:
    scope = Scope(uid, ZONE, anchor)
    days = {d.day: d for d in snapshots(session, scope, anchor - DAYS * DAY, anchor + DAY)}
    session.flush()
    signal = context.active(session, [uid], None).get(uid)
    for day in days:
        current = context.merge(Context(), signal) if day == anchor else Context()
        assessment = evaluate(scope, day, days, RULES, current, at(anchor))
        if assessment.metrics.active_pain:
            continue
        session.add(
            ReadinessSnapshot(
                athlete_id=uid,
                day=day,
                calculation_version=VERSION,
                rule_version=RULES.version,
                assessed_at=assessment.assessed_at,
                valid_until=assessment.valid_until,
                payload=assessment.model_dump(mode="json"),
            )
        )
    session.flush()


def populate(session: Session, ids: list[UUID], anchor: date) -> None:
    profiles = [
        Profile(
            id=uid,
            display_name=f"{LABEL} · {handle}",
            role="coach" if i < 2 else "athlete",
            minor=False,
            status="active",
            timezone=ZONE,
        )
        for i, (uid, handle) in enumerate(zip(ids, HANDLES, strict=True))
    ]
    session.add_all(profiles)
    session.add(Institution(id=key(SCHOOL), name=SCHOOL, archived=False))
    session.flush()
    session.add_all(
        Consent(
            profile_id=uid,
            kind="self",
            evidence_ref="synthetic-v1",
            version="v1",
            recorded_at=at(anchor - (DAYS + 2) * DAY),
        )
        for uid in ids
    )
    session.flush()
    for i, sport in enumerate(SPORTS):
        squad(session, ids[i], sport, ids[2 + i * 10 : 12 + i * 10], anchor)
    for number, uid in enumerate(ids[2:], 1):
        sport = SPORTS[(number - 1) // 10]
        history(session, number, uid, sport, anchor)
        if number in (6, 16):
            pain(session, uid, ids[0] if number == 6 else None, sport, anchor)
        derive(session, uid, anchor)
    monday = anchor - anchor.weekday() * DAY
    for actor in profiles:
        as_actor(session, actor.id)
        for week in range(4):
            generate_week(session, session, actor, str(monday - week * 7 * DAY))

    # Normal notification triggers allocate random IDs and transaction-specific plan
    # keys. Stabilize the demo inbox before its first commit. No subscriptions exist.
    for note in session.scalars(select(Notification).where(Notification.user_id.in_(ids))):
        if note.plan_id:
            note.event_key = f"plan:{note.plan_id}:synthetic"
        note.id = key(f"inbox:{note.user_id}:{note.event_key}")
        if note.local_day:
            note.created_at = at(note.local_day + 7 * DAY)
        elif note.event_id:
            note.created_at = at(anchor - DAY, 18)
        else:
            note.created_at = at(anchor)
    session.flush()
