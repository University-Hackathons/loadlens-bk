from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PlannedSession(Base):
    __tablename__ = "planned_sessions"
    __table_args__ = (Index("ix_plan_calendar", "team_id", "session_at", "id"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Only original single-athlete plans use this field.
    athlete_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), index=True
    )
    team_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.teams.id", ondelete="CASCADE")
    )
    venue_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.training_venues.id", ondelete="SET NULL")
    )
    timezone: Mapped[str] = mapped_column(server_default="Asia/Colombo")
    title: Mapped[str]
    activity: Mapped[str] = mapped_column(server_default="practice")
    session_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_minutes: Mapped[int | None]
    expected_rpe: Mapped[int | None]
    status: Mapped[str] = mapped_column(server_default="scheduled")


class AthleteSessionAssignment(Base):
    __tablename__ = "athlete_session_assignments"
    __table_args__ = (Index("ix_assignment_athlete", "athlete_id", "planned_session_id"),)
    planned_session_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.planned_sessions.id", ondelete="CASCADE"), primary_key=True
    )
    athlete_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), primary_key=True
    )
    duration_minutes: Mapped[int | None]
    expected_rpe: Mapped[int | None]
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
