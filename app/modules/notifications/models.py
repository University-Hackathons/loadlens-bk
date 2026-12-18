from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def profile() -> ForeignKey:
    return ForeignKey("loadlens.profiles.id", ondelete="CASCADE")


class Preferences(Base):
    __tablename__ = "notification_preferences"
    user_id: Mapped[UUID] = mapped_column(profile(), primary_key=True)
    enabled: Mapped[bool] = mapped_column(server_default="true")
    push_enabled: Mapped[bool] = mapped_column(server_default="false")
    muted: Mapped[list[str]] = mapped_column(ARRAY(String), server_default="{}")
    wellness_hour: Mapped[int] = mapped_column(server_default="8")


class Subscription(Base):
    __tablename__ = "push_subscriptions"
    __table_args__ = (UniqueConstraint("user_id", "session_id"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(profile(), index=True)
    session_id: Mapped[UUID]
    token: Mapped[str] = mapped_column(unique=True, deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "event_key"),
        Index("ix_inbox", "user_id", "created_at", "id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    user_id: Mapped[UUID] = mapped_column(profile())
    event_key: Mapped[str]
    kind: Mapped[str]
    team_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.teams.id", ondelete="CASCADE")
    )
    member_id: Mapped[UUID | None] = mapped_column(profile())
    plan_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.planned_sessions.id", ondelete="CASCADE")
    )
    event_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.injury_notification_events.id", ondelete="CASCADE")
    )
    local_day: Mapped[date | None]
    session_count: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Delivery(Base):
    __tablename__ = "notification_delivery"
    __table_args__ = (Index("ix_delivery_due", "state", "next_at"),)
    notification_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.notifications.id", ondelete="CASCADE"), primary_key=True
    )
    subscription_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.push_subscriptions.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[str] = mapped_column(server_default="pending")
    attempts: Mapped[int] = mapped_column(server_default="0")
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JobRun(Base):
    __tablename__ = "notification_jobs"
    __table_args__ = (Index("ix_job_expiry", "created_at"),)
    user_id: Mapped[UUID] = mapped_column(profile(), primary_key=True)
    job: Mapped[str] = mapped_column(primary_key=True)
    slot: Mapped[str] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
