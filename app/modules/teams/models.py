from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str]
    sport: Mapped[str]
    institution: Mapped[str]
    description: Mapped[str]
    athlete_limit: Mapped[int]
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Membership(Base):
    __tablename__ = "team_memberships"
    team_id: Mapped[UUID] = mapped_column(ForeignKey(Team.id, ondelete="CASCADE"), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    status: Mapped[str]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Invitation(Base):
    __tablename__ = "team_invitations"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    team_id: Mapped[UUID] = mapped_column(ForeignKey(Team.id, ondelete="CASCADE"), index=True)
    digest: Mapped[str] = mapped_column(unique=True, deferred=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Venue(Base):
    __tablename__ = "training_venues"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    team_id: Mapped[UUID] = mapped_column(ForeignKey(Team.id, ondelete="CASCADE"), index=True)
    name: Mapped[str]
    latitude: Mapped[float]
    longitude: Mapped[float]
    timezone: Mapped[str]


class MembershipEvent(Base):
    __tablename__ = "membership_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[UUID] = mapped_column(ForeignKey(Team.id, ondelete="CASCADE"), index=True)
    athlete_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="SET NULL")
    )
    actor_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="SET NULL")
    )
    status: Mapped[str]
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
