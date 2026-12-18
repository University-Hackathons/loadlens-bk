from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.notifications.models import Notification


def unread_count(session: Session) -> int:
    # Forced RLS filters recipient, team membership and live injury grants.
    return (
        session.scalar(
            select(func.count()).select_from(Notification).where(Notification.read_at.is_(None))
        )
        or 0
    )
