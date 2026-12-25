from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from statistics import mean
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import Date, cast, func, select, text
from sqlalchemy.orm import Session, load_only

from app.modules.accounts.models import Profile
from app.modules.analytics import service as analytics
from app.modules.analytics.engine import DAY, LOOKBACK, Scope, calculate
from app.modules.coach_risk import service as risk
from app.modules.heat.models import HeatAssessment
from app.modules.injuries.models import InjuryReport
from app.modules.injuries.service import audit
from app.modules.readiness.engine import evaluate
from app.modules.readiness.schemas import Context, Status
from app.modules.readiness.service import Readiness
from app.modules.reports import summary as dto
from app.modules.teams.models import Venue

type Assignment = tuple[UUID, date, bool]


def window(period: dto.Period, start: date | None, until: date | None, today: date) -> dto.Window:
    if period == "week":
        if until or (start and (start.year in (1, 9999) or start > today)):
            raise HTTPException(422)
        anchor = start or today
        start = anchor - anchor.weekday() * DAY
        until = start + 7 * DAY
    if (
        not start
        or not until
        or start <= date.min + (LOOKBACK + 28) * DAY
        or until.year >= 9999
        or not 1 <= (until - start).days <= 366
    ):
        raise HTTPException(422)
    if start > today:
        raise HTTPException(422)
    return dto.Window(start=start, until=until, period=period)


def compliance(assignments: list[Assignment], observed: set[tuple[UUID, date]]) -> dto.Compliance:
    required = {(uid, day) for uid, day, _ in assignments}
    checks = len(required & observed)
    logs = sum(done for _, _, done in assignments)
    return dto.Compliance(
        sessions=dto.Rate(completed=logs, expected=len(assignments)),
        check_ins=dto.Rate(completed=checks, expected=len(required)),
        combined=dto.Rate(completed=logs + checks, expected=len(assignments) + len(required)),
    )


def assignments(
    session: Session, actor: Profile, team_id: UUID | None, w: dto.Window
) -> list[Assignment]:
    rows = session.execute(
        text("""
        SELECT a.athlete_id,timezone(coalesce(m.timezone,:zone),a.session_at)::date AS day,
               a.logged FROM loadlens.report_assignments a
        LEFT JOIN loadlens.analytics_members m ON m.team_id=a.team_id
            AND m.athlete_id=a.athlete_id
        WHERE ((CAST(:team AS uuid) IS NULL AND a.athlete_id=:uid) OR a.team_id=:team)
        AND a.ends_at<=statement_timestamp()
        AND timezone(coalesce(m.timezone,:zone),a.session_at)::date>=:start
        AND timezone(coalesce(m.timezone,:zone),a.session_at)::date<:until
    """),
        {
            "team": team_id,
            "uid": actor.id,
            "zone": actor.timezone,
            "start": w.start,
            "until": w.until,
        },
    )
    return [(row.athlete_id, row.day, row.logged) for row in rows]


def coaching(session: Session, actor: Profile, team_id: UUID, w: dto.Window) -> dto.Coaching:
    params = {"team": team_id, "zone": actor.timezone, "start": w.start, "until": w.until}
    events = session.execute(
        text("""
        SELECT kind,timezone(:zone,recorded_at)::date AS day
        FROM loadlens.coach_risk_actions WHERE team_id=:team
        AND timezone(:zone,recorded_at)::date>=:start AND timezone(:zone,recorded_at)::date<:until
    """),
        params,
    ).all()
    counts = Counter(row.kind for row in events)
    weeks = {}
    monday = w.start - w.start.weekday() * DAY
    while (
        monday < w.until and monday <= datetime.now(UTC).astimezone(ZoneInfo(actor.timezone)).date()
    ):
        weeks[monday] = False
        monday += 7 * DAY
    for row in events:
        weeks[row.day - row.day.weekday() * DAY] = True
    # One adjustment can satisfy only the latest preceding visible alert for this athlete.
    flags = session.execute(
        text("""
        WITH alerts AS (
         SELECT member_id,created_at,lead(created_at) OVER
            (PARTITION BY member_id ORDER BY created_at,id) AS next_at
         FROM loadlens.notifications WHERE team_id=:team AND kind='red_flag'
         AND timezone(:zone,created_at)::date>=:start AND timezone(:zone,created_at)::date<:until)
        SELECT count(*) AS total,count(*) FILTER (WHERE EXISTS (
          SELECT FROM loadlens.coach_risk_actions c WHERE c.team_id=:team
           AND c.athlete_id=alerts.member_id AND c.kind='adjustment'
           AND c.recorded_at>=alerts.created_at
           AND c.recorded_at<alerts.created_at+interval '7 days'
           AND (alerts.next_at IS NULL OR c.recorded_at<alerts.next_at)
           AND timezone(:zone,c.recorded_at)::date<:until)) AS adjusted FROM alerts
    """),
        params,
    ).one()
    return dto.Coaching(
        acknowledgements=counts["acknowledge"],
        reviews=counts["review"],
        adjustments=counts["adjustment"],
        active_by_week=weeks,
        red_alerts_followed_by_adjustment=dto.Rate(completed=flags.adjusted, expected=flags.total),
    )


def heat(session: Session, actor: Profile, team_id: UUID, w: dto.Window) -> list[dto.Advisory]:
    day = cast(func.timezone(actor.timezone, HeatAssessment.assessed_at), Date)
    rows = session.execute(
        select(
            HeatAssessment.assessed_at,
            HeatAssessment.venue_id,
            HeatAssessment.payload["recommendation"].as_string().label("recommendation"),
            HeatAssessment.payload["heat_index_c"].as_float().label("heat_index_c"),
        )
        .join(Venue)
        .where(Venue.team_id == team_id, day >= w.start, day < w.until)
        .order_by(HeatAssessment.assessed_at, HeatAssessment.id)
    )
    return [dto.Advisory.model_validate(row, from_attributes=True) for row in rows]


def injury_count(session: Session, actor: Profile, team_id: UUID | None, w: dto.Window) -> int:
    query = select(InjuryReport).where(
        InjuryReport.report_date >= w.start, InjuryReport.report_date < w.until
    )
    if team_id:
        query = query.where(InjuryReport.team_id == team_id, InjuryReport.coach_id == actor.id)
    else:
        query = query.where(InjuryReport.athlete_id == actor.id)

    reports = list(
        session.scalars(query.options(load_only(InjuryReport.id, InjuryReport.athlete_id)))
    )
    audit(session, actor, reports, "read")
    return len(reports)


def build(
    session: Session, actor: Profile, team_id: UUID | None, w: dto.Window, engine: Readiness
) -> dto.Report:
    now = datetime.now(UTC)
    if team_id:
        members = session.execute(
            text("""SELECT m.athlete_id,m.timezone,m.updated_at,r.display_name
            FROM loadlens.analytics_members m JOIN loadlens.team_roster(:team) r
            ON r.athlete_id=m.athlete_id WHERE m.team_id=:team
            ORDER BY r.display_name,m.athlete_id"""),
            {"team": team_id},
        ).all()
        zones = {m.athlete_id: m.timezone for m in members}
        joined = {
            m.athlete_id: m.updated_at.astimezone(ZoneInfo(m.timezone)).date() for m in members
        }
        loads, rest, wellness = risk.observations(
            session, team_id, list(zones), w.start, w.until - DAY
        )
    else:
        zones = {actor.id: actor.timezone}
        joined = {}
    totals: Counter[Status] = Counter()
    days: dict[date, dto.Day] = {}
    scores: dict[date, list[float]] = defaultdict(list)
    observed: set[tuple[UUID, date]] = set()
    for uid, zone in zones.items():
        today = now.astimezone(ZoneInfo(zone)).date()
        end = min(w.until, today + DAY)
        if end <= w.start:
            continue
        scope = Scope(uid, zone, today, team_id)
        start = w.start - 28 * DAY
        series = (
            calculate(scope, start, end, loads[uid], rest[uid], wellness[uid])
            if team_id
            else analytics.observations(session, scope, start, end)
        )
        history = {d.day: d for d in series}
        for day, value in history.items():
            if day < w.start:
                continue
            point = days.setdefault(day, dto.Day(day=day, readiness=dict.fromkeys(risk.RANK, 0)))
            point.sessions += value.data_quality.session_count
            if value.daily_load.value is not None:
                point.total_load = (point.total_load or 0) + int(value.daily_load.value)
            if value.wellness_score.value is not None:
                scores[day].append(value.wellness_score.value)
                observed.add((uid, day))
            if day >= joined.get(uid, w.start):
                status = evaluate(scope, day, history, engine.rules, Context(), now).status
                point.readiness[status] += 1
                totals[status] += 1
    for day, values in scores.items():
        days[day].wellness_samples = len(values)
        days[day].mean_wellness = mean(values)
    all_scores = [score for values in scores.values() for score in values]
    known = [p.total_load for p in days.values() if p.total_load is not None]
    due = assignments(session, actor, team_id, w)
    by_member: dict[UUID, list[Assignment]] = defaultdict(list)
    for assignment in due:
        by_member[assignment[0]].append(assignment)
    return dto.Report(
        athlete_compliance=[
            dto.Member(
                athlete_id=m.athlete_id,
                display_name=m.display_name,
                compliance=compliance(by_member[m.athlete_id], observed),
            )
            for m in members
        ]
        if team_id
        else [],
        window=w,
        team_id=team_id,
        athletes=len(zones),
        sessions=sum(p.sessions for p in days.values()),
        total_load=sum(known) if known else None,
        mean_wellness=mean(all_scores) if all_scores else None,
        compliance=compliance(due, observed),
        readiness={k: totals[k] for k in risk.RANK},
        rule_version=engine.rules.version,
        rule_mode=engine.rules.mode,
        days=[days[d] for d in sorted(days)],
        coaching=coaching(session, actor, team_id, w) if team_id else None,
        heat_history=heat(session, actor, team_id, w) if team_id else None,
        reported_injury_events=injury_count(session, actor, team_id, w),
        limitations=[
            "visible_records_only",
            "training_and_wellness_reconstruction",
            "days_lost_unavailable",
            "survey_unavailable",
            "not_medical_clearance",
        ]
        + (["shared_data_only", "observed_alerts_only"] if team_id else []),
    )
