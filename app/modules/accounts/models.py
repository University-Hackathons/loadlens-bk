from datetime import datetime
from uuid import UUID

from sqlalchemy import Column, DateTime, ForeignKey, Table, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# External table, managed exclusively by Supabase.
auth_users = Table("users", Base.metadata, Column("id", Uuid, primary_key=True), schema="auth")


class Profile(Base):
    __tablename__ = "profiles"
    id: Mapped[UUID] = mapped_column(
        ForeignKey(auth_users.c.id, ondelete="CASCADE"), primary_key=True
    )
    display_name: Mapped[str]
    language: Mapped[str] = mapped_column(server_default="en")
    timezone: Mapped[str] = mapped_column(server_default="Asia/Colombo")
    role: Mapped[str] = mapped_column(server_default="athlete")
    status: Mapped[str]
    minor: Mapped[bool]
    deletion_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Consent(Base):
    __tablename__ = "consents"
    profile_id: Mapped[UUID] = mapped_column(
        ForeignKey(Profile.id, ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(primary_key=True)
    version: Mapped[str] = mapped_column(primary_key=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    evidence_ref: Mapped[str | None]
