"""Claim one device at a time. PostgreSQL releases abandoned claims on disconnect."""

from datetime import UTC, datetime, timedelta
from random import randint
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.api.dependencies.authorization import active_profile
from app.db.session import Database
from app.integrations.fcm import PushProvider, Result
from app.modules.accounts.models import Profile
from app.modules.notifications.models import Delivery, Notification, Preferences, Subscription


def allowed(session: Session, item: Notification, now: datetime, profile: Profile) -> bool:
    if profile.deletion_requested_at:
        return False
    try:
        active_profile(profile, session)
    except HTTPException:
        return False
    # The restricted connection enforces the same live grants as the HTTP inbox.
    row = session.get(Notification, item.id)
    prefs = session.get(Preferences, item.user_id)
    if (
        not row
        or row.read_at
        or not prefs
        or not prefs.enabled
        or not prefs.push_enabled
        or row.kind in prefs.muted
        or now - row.created_at > timedelta(days=1)
    ):
        return False
    if row.kind == "wellness_reminder":
        return row.local_day == now.astimezone(
            ZoneInfo(profile.timezone)
        ).date() and not session.scalar(
            text("SELECT 1 FROM loadlens.wellness_logs WHERE wellness_date=:day"),
            {"day": row.local_day},
        )
    if row.kind == "training_reminder":
        return bool(
            session.scalar(
                text("""SELECT 1 FROM loadlens.planned_sessions p
            WHERE p.id=:pid AND p.status IN ('completed','scheduled') AND NOT EXISTS
            (SELECT FROM loadlens.training_logs WHERE planned_session_id=p.id)"""),
                {"pid": row.plan_id},
            )
        )
    return True


def deliver(operator: Engine, db: Database, provider: PushProvider, limit: int = 100) -> int:
    processed = 0
    for _ in range(limit):
        with Session(operator) as session, session.begin():
            now = datetime.now(UTC)
            row = session.execute(
                select(Delivery, Notification, Subscription)
                .join(Notification, Notification.id == Delivery.notification_id)
                .join(Subscription, Subscription.id == Delivery.subscription_id)
                .where(Delivery.state == "pending", Delivery.next_at <= now)
                .order_by(Delivery.next_at, Delivery.notification_id)
                .limit(1)
                .with_for_update(of=[Delivery, Subscription], skip_locked=True)
            ).first()
            if not row:
                break
            processed += 1
            attempt, item, device = row
            live = session.scalar(
                text("SELECT verified FROM loadlens_identity.check_session(:uid,:sid)"),
                {"uid": device.user_id, "sid": device.session_id},
            )
            if not live:
                session.delete(device)
                continue
            with db.session(item.user_id) as scoped:
                profile = scoped.get(Profile, item.user_id)
                if (
                    not profile
                    or device.user_id != item.user_id
                    or not allowed(scoped, item, now, profile)
                ):
                    attempt.state = "cancelled"
                    continue
                language = profile.language
            attempt.attempts += 1
            try:
                result = provider.send(device.token, item.id, language)
            except Exception:
                result = Result("retry")
            if result.state == "invalid":
                session.flush()
                session.delete(device)
            elif result.state == "sent":
                attempt.state = "sent"
                attempt.sent_at = datetime.now(UTC)
            elif result.state == "retry" and attempt.attempts < 6:
                delay = max(result.retry_after, 60 * 2 ** (attempt.attempts - 1)) + randint(0, 30)
                attempt.next_at = now + timedelta(seconds=delay)
            else:
                attempt.state = "failed"
    return processed
