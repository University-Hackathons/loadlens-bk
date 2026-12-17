from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class HeatAssessment(Base):
    __tablename__ = "heat_assessments"
    __table_args__ = (Index("ix_heat_venue_history", "venue_id", "assessed_at", "id"),)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    venue_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.training_venues.id", ondelete="CASCADE")
    )
    assessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)
