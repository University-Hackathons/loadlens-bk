from datetime import date, datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RestDay(Base):
    __tablename__ = "rest_days"
    __table_args__ = (Index("ix_rest_team_day", "shared_team_id", "day", "athlete_id"),)
    athlete_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(primary_key=True)
    shared_team_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.teams.id", ondelete="SET NULL")
    )
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        onupdate=func.clock_timestamp(),
    )


class Snapshot(Base):
    __tablename__ = "analytics_snapshots"
    athlete_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(primary_key=True)
    calculation_version: Mapped[str] = mapped_column(primary_key=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
