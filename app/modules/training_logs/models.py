from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Computed, DateTime, ForeignKey, Index, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TrainingLog(Base):
    __tablename__ = "training_logs"
    __table_args__ = (
        UniqueConstraint("athlete_id", "idempotency_id", name="uq_training_submission"),
        Index("ix_training_history", "athlete_id", "session_at", "id"),
        Index("ix_training_team", "team_id", "session_at", "id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    athlete_id: Mapped[UUID] = mapped_column(ForeignKey("loadlens.profiles.id", ondelete="CASCADE"))
    team_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.teams.id", ondelete="SET NULL")
    )
    planned_session_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.planned_sessions.id", ondelete="SET NULL")
    )
    session_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    activity: Mapped[str]
    duration_minutes: Mapped[int]
    rpe: Mapped[int]
    session_load: Mapped[int] = mapped_column(Computed("duration_minutes * rpe", persisted=True))
    notes: Mapped[str | None]
    idempotency_id: Mapped[UUID]
    submission_hash: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.clock_timestamp()
    )


class DeletedSubmission(Base):
    """Keep only the key so a delayed offline retry cannot restore deleted content."""

    __tablename__ = "deleted_training_submissions"
    athlete_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), primary_key=True
    )
    idempotency_id: Mapped[UUID] = mapped_column(primary_key=True)


class PlannedSession(Base):
    __tablename__ = "planned_sessions"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str]
    session_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
