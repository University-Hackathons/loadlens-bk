from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Receipt(Base):
    """An immutable acknowledgement. Do not retain notes or log contents here."""

    __tablename__ = "sync_receipts"
    athlete_id: Mapped[UUID] = mapped_column(
        ForeignKey("loadlens.profiles.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(primary_key=True)
    idempotency_id: Mapped[UUID] = mapped_column(primary_key=True)
    digest: Mapped[str]
    record_id: Mapped[UUID]
    version: Mapped[int]
    client_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
