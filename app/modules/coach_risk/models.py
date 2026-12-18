from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CoachingAction(Base):
    __tablename__ = "coach_risk_actions"
    __table_args__ = (
        Index("ix_coach_actions_history", "team_id", "athlete_id", "recorded_at", "id"),
        Index(
            "ix_plan_actions",
            "planned_session_id",
            "recorded_at",
            postgresql_where=text("planned_session_id IS NOT NULL"),
        ),
        UniqueConstraint("team_id", "flag_id", "kind", name="uq_coach_flag_event"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    team_id: Mapped[UUID] = mapped_column(ForeignKey("loadlens.teams.id", ondelete="CASCADE"))
    coach_id: Mapped[UUID] = mapped_column(ForeignKey("loadlens.profiles.id", ondelete="CASCADE"))
    athlete_id: Mapped[UUID] = mapped_column(ForeignKey("loadlens.profiles.id", ondelete="CASCADE"))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    planned_session_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.planned_sessions.id", ondelete="CASCADE")
    )
    flag_id: Mapped[str | None]
    day: Mapped[date | None]
    kind: Mapped[str]
    note: Mapped[str | None]
    follow_up_date: Mapped[date | None]
