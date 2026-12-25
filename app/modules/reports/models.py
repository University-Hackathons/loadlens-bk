from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Export(Base):
    __tablename__ = "report_exports"
    __table_args__ = (Index("ix_report_export_actor", "actor_id", "created_at"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("loadlens.profiles.id", ondelete="CASCADE"))
    team_id: Mapped[UUID | None]
    start: Mapped[date]
    until: Mapped[date]
    period: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class WeeklySummary(Base):
    __tablename__ = "weekly_reports"
    actor_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), primary_key=True
    )
    scope_id: Mapped[UUID] = mapped_column(primary_key=True)
    week_start: Mapped[date] = mapped_column(primary_key=True)
    team_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.teams.id", ondelete="CASCADE")
    )
    sessions: Mapped[int]
    total_load: Mapped[int | None]
    assigned: Mapped[int]
    logged: Mapped[int]
