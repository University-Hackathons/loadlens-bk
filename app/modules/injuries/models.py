from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def instant() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class InjuryReport(Base):
    __tablename__ = "injury_reports"
    __table_args__ = (
        Index("ix_injury_owner", "athlete_id", "report_date", "id"),
        Index("ix_injury_shared", "team_id", "coach_id", "athlete_id"),
        Index("ix_injury_expiry", "expires_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    athlete_id: Mapped[UUID] = mapped_column(ForeignKey("loadlens.profiles.id", ondelete="CASCADE"))
    team_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.teams.id", ondelete="SET NULL")
    )
    coach_id: Mapped[UUID | None]
    share_id: Mapped[UUID | None]
    shared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    report_date: Mapped[date]
    onset_date: Mapped[date]
    body_area: Mapped[str]
    pain_severity: Mapped[int]
    status: Mapped[str]
    consent_version: Mapped[str]
    created_at: Mapped[datetime] = instant()
    updated_at: Mapped[datetime] = instant()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PrivateDescription(Base):
    __tablename__ = "injury_private_descriptions"
    report_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.injury_reports.id", ondelete="CASCADE"), primary_key=True
    )
    description: Mapped[str]


class InjuryReportUpdate(Base):
    __tablename__ = "injury_report_updates"
    __table_args__ = (
        Index("ix_injury_timeline", "report_id", "created_at"),
        Index(
            "uq_injury_ack", "share_id", unique=True, postgresql_where=text("kind = 'acknowledged'")
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    report_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.injury_reports.id", ondelete="CASCADE")
    )
    share_id: Mapped[UUID | None]
    actor_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="SET NULL")
    )
    kind: Mapped[str]
    action: Mapped[str | None]
    note: Mapped[str | None]
    pain_severity: Mapped[int | None]
    created_at: Mapped[datetime] = instant()


class InjuryAccess(Base):
    __tablename__ = "injury_access"
    __table_args__ = (Index("ix_injury_audit_time", "created_at"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("loadlens.profiles.id", ondelete="CASCADE"))
    athlete_id: Mapped[UUID] = mapped_column(ForeignKey("loadlens.profiles.id", ondelete="CASCADE"))
    report_id: Mapped[UUID]
    operation: Mapped[str]
    created_at: Mapped[datetime] = instant()


class InjuryEvent(Base):
    __tablename__ = "injury_notification_events"
    __table_args__ = (Index("ix_injury_recipient", "recipient_id", "created_at"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    report_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.injury_reports.id", ondelete="CASCADE")
    )
    recipient_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE")
    )
    share_id: Mapped[UUID]
    kind: Mapped[str]
    created_at: Mapped[datetime] = instant()
