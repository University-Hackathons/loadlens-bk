from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WellnessLog(Base):
    __tablename__ = "wellness_logs"
    __table_args__ = (
        UniqueConstraint("athlete_id", "wellness_date", name="uq_wellness_day"),
        Index("ix_wellness_shared", "shared_team_id", "wellness_date", "athlete_id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    athlete_id: Mapped[UUID] = mapped_column(ForeignKey("loadlens.profiles.id", ondelete="CASCADE"))
    wellness_date: Mapped[date]
    sleep_quality: Mapped[int]
    muscle_soreness: Mapped[int]
    fatigue: Mapped[int]
    stress: Mapped[int]
    mood: Mapped[int]
    notes: Mapped[str | None]
    shared_team_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.teams.id", ondelete="SET NULL")
    )
    idempotency_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    version: Mapped[int] = mapped_column(server_default="1")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        onupdate=func.clock_timestamp(),
    )


class WellnessSubmission(Base):
    """Retain keys across edits so a stale retry cannot overwrite a newer check-in."""

    __tablename__ = "wellness_submissions"
    athlete_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), primary_key=True
    )
    idempotency_id: Mapped[UUID] = mapped_column(primary_key=True)
    wellness_date: Mapped[date]
    digest: Mapped[str]
