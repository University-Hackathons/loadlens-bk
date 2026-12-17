from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Profile
from app.modules.analytics.engine import DAY
from app.modules.dashboard import schemas as dto
from app.modules.readiness.service import Readiness
from app.modules.teams.models import Membership, Team
from app.modules.teams.service import visible_teams
from app.modules.training_logs.models import PlannedSession, TrainingLog
from app.modules.training_logs.schemas import PlannedOption

PREVIEW_LIMIT = 5
TREND_DAYS = 14


def athlete_dashboard(
    session: Session, athlete: Profile, engine: Readiness
) -> dto.AthleteDashboard:
    assessment, days = engine.personal_today(session, athlete)
    today = days[assessment.day]
    trend = (days[today.day - offset * DAY] for offset in reversed(range(TREND_DAYS)))
    memberships = (
        visible_teams(athlete)
        .with_only_columns(
            Membership.team_id,
            Team.name,
            Team.sport,
            Team.institution,
            Membership.status,
            maintain_column_froms=True,
        )
        .order_by(Team.name, Team.id)
    )
    recent = (
        select(
            TrainingLog.id,
            TrainingLog.team_id,
            TrainingLog.session_at,
            TrainingLog.activity,
            TrainingLog.duration_minutes,
            TrainingLog.rpe,
            TrainingLog.session_load,
        )
        .where(TrainingLog.athlete_id == athlete.id)
        .order_by(TrainingLog.session_at.desc(), TrainingLog.id.desc())
        .limit(PREVIEW_LIMIT)
    )
    upcoming = (
        select(PlannedSession.id, PlannedSession.title, PlannedSession.session_at)
        .where(
            PlannedSession.athlete_id == athlete.id,
            PlannedSession.session_at > func.now(),
        )
        .order_by(PlannedSession.session_at, PlannedSession.id)
        .limit(PREVIEW_LIMIT)
    )
    return dto.AthleteDashboard(
        profile=dto.ProfileSummary.model_validate(athlete),
        memberships=[
            dto.CurrentMembership.model_validate(row)
            for row in session.execute(memberships).mappings()
        ],
        readiness=assessment,
        wellness_today=dto.WellnessToday(
            wellness_date=today.day, completed=today.wellness is not None
        ),
        recent_training_logs=[
            dto.RecentTrainingLog.model_validate(row) for row in session.execute(recent).mappings()
        ],
        weekly_training_load=today.weekly_load,
        analytics=dto.AnalyticsSummary.model_validate(today),
        trends=[dto.TrendPoint.model_validate(row) for row in trend],
        logging_completeness=dto.LoggingCompleteness(
            training=today.training_completeness, wellness=today.wellness_completeness
        ),
        upcoming_sessions=[
            PlannedOption.model_validate(row) for row in session.execute(upcoming).mappings()
        ],
        unread_notification_count=dto.NotificationsUnavailable(),
    )
