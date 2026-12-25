from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Institution(Base):
    __tablename__ = "institutions"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str]
    archived: Mapped[bool]


class InstitutionTeam(Base):
    __tablename__ = "institution_teams"
    team_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.teams.id", ondelete="CASCADE"), primary_key=True
    )
    institution_id: Mapped[UUID] = mapped_column(ForeignKey(Institution.id))


class InstitutionAccess(Base):
    __tablename__ = "institution_access"
    institution_id: Mapped[UUID] = mapped_column(ForeignKey(Institution.id), primary_key=True)
    profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), primary_key=True
    )
    scope: Mapped[str] = mapped_column(primary_key=True)


class PlanEntitlement(Base):
    __tablename__ = "plan_entitlements"
    institution_id: Mapped[UUID] = mapped_column(ForeignKey(Institution.id), primary_key=True)
    plan: Mapped[str] = mapped_column(primary_key=True)
    feature: Mapped[str] = mapped_column(primary_key=True)
    quota: Mapped[int]


class Limits(Base):
    __tablename__ = "platform_limits"
    singleton: Mapped[bool] = mapped_column(primary_key=True)
    accounts: Mapped[int | None]
    teams_per_coach: Mapped[int | None]


class DeletionReview(Base):
    __tablename__ = "deletion_reviews"
    profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), primary_key=True
    )
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AdminAudit(Base):
    __tablename__ = "admin_events"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    actor_id: Mapped[UUID | None]
    action: Mapped[str]
    target_id: Mapped[UUID | None]
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
