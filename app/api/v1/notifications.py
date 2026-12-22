from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.api.dependencies.authentication import Actor
from app.api.dependencies.authorization import ActiveProfile, RequestSession
from app.core.errors import ErrorResponse
from app.modules.notifications import schemas as dto
from app.modules.notifications.models import Notification, Preferences, Subscription
from app.modules.notifications.service import unread_count

router = APIRouter(
    tags=["Notifications"],
    responses={
        code: {"model": ErrorResponse, "description": description}
        for code, description in {
            401: "Sign in required",
            403: "Inactive account or missing consent",
            404: "Notification or subscription unavailable",
            409: "Token registered elsewhere",
            422: "Invalid request",
        }.items()
    },
)


@router.get("/notifications")
def inbox(
    actor: ActiveProfile,
    session: RequestSession,
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
) -> dto.Inbox:
    """Use the current profile language with English fallback."""
    query = select(Notification)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    rows = session.scalars(
        query.order_by(Notification.created_at.desc(), Notification.id)
        .offset(offset)
        .limit(limit + 1)
    ).all()
    unread = unread_count(session)
    return dto.Inbox(
        items=[dto.Item.localized(row, actor.language) for row in rows[:limit]],
        unread_count=unread,
        limit=limit,
        offset=offset,
        total=unread
        if unread_only
        else (session.scalar(select(func.count()).select_from(Notification)) or 0),
        has_more=len(rows) > limit,
    )


@router.post("/notifications/read-all")
def mark_all(session: RequestSession) -> dto.UnreadCount:
    session.execute(
        update(Notification).where(Notification.read_at.is_(None)).values(read_at=datetime.now(UTC))
    )
    return dto.UnreadCount(unread_count=unread_count(session))


@router.patch("/notifications/{notification_id}")
def mark(
    notification_id: UUID, data: dto.Read, actor: ActiveProfile, session: RequestSession
) -> dto.Item:
    row = session.get(Notification, notification_id)
    if not row:
        raise HTTPException(404)
    row.read_at = (row.read_at or datetime.now(UTC)) if data.read else None
    session.flush()
    return dto.Item.localized(row, actor.language)


@router.get("/notification-preferences")
def preferences(actor: ActiveProfile, session: RequestSession) -> dto.SettingsView:
    row = session.get(Preferences, actor.id)
    return dto.SettingsView.model_validate(row) if row else dto.SettingsView()


@router.patch("/notification-preferences")
def change(
    data: dto.SettingsPatch, actor: ActiveProfile, session: RequestSession
) -> dto.SettingsView:
    """Global opt-out, web push opt-in, muted categories and local wellness reminder hour."""
    row = session.get(Preferences, actor.id)
    if not row:
        row = Preferences(user_id=actor.id)
        session.add(row)
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    session.flush()
    return dto.SettingsView.model_validate(row)


@router.get("/push-subscriptions")
def devices(actor: Actor, session: RequestSession) -> list[dto.Device]:
    return [
        dto.Device(id=d.id, created_at=d.created_at, current=d.session_id == actor.session_id)
        for d in session.scalars(select(Subscription))
    ]


@router.post("/push-subscriptions")
def register(
    data: dto.DeviceInput, actor: ActiveProfile, identity: Actor, session: RequestSession
) -> dto.Device:
    """Register one browser subscription for the verified login session."""
    device = session.scalar(
        select(Subscription).where(
            Subscription.user_id == actor.id,
            Subscription.token == data.token,
            Subscription.session_id == identity.session_id,
        )
    )
    if device is None:
        session.execute(
            delete(Subscription).where(
                Subscription.user_id == actor.id,
                (Subscription.session_id == identity.session_id)
                | (Subscription.token == data.token),
            )
        )
        session.execute(
            insert(Subscription)
            .values(
                user_id=actor.id,
                session_id=identity.session_id,
                token=data.token,
            )
            .on_conflict_do_nothing()
        )
        device = session.scalar(
            select(Subscription).where(
                Subscription.user_id == actor.id,
                Subscription.token == data.token,
                Subscription.session_id == identity.session_id,
            )
        )
    if not device:
        raise HTTPException(409)
    return dto.Device(id=device.id, created_at=device.created_at, current=True)


@router.delete("/push-subscriptions/session", status_code=204)
def unregister_session(identity: Actor, session: RequestSession) -> Response:
    """Disassociate this login session before sign-out."""
    session.execute(delete(Subscription).where(Subscription.session_id == identity.session_id))
    return Response(status_code=204)


@router.delete("/push-subscriptions/{subscription_id}", status_code=204)
def unregister(subscription_id: UUID, session: RequestSession) -> Response:
    """Remove a revoked device and its queued deliveries."""
    device = session.get(Subscription, subscription_id)
    if not device:
        raise HTTPException(404)
    session.delete(device)
    return Response(status_code=204)
