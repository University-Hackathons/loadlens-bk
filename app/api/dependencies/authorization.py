from collections.abc import Callable
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies.authentication import Actor
from app.api.dependencies.database import IdentitySession
from app.modules.accounts.models import Consent, Profile

Role = Literal["athlete", "coach", "admin"]
POLICY = "v1"


def require_owner(actor: Actor, owner_id: UUID) -> None:
    if owner_id != actor.subject:
        raise HTTPException(403)


def own_profile(actor: Actor, session: IdentitySession) -> Profile:
    # FOR NO KEY UPDATE still serializes profile changes, while allowing membership
    # audit foreign keys to take a key-share lock during a concurrent coach action.
    profile = session.get(Profile, actor.subject, with_for_update={"key_share": True})
    if profile is None:
        # UPDATE policies hide disabled and deletion-pending rows from locking reads.
        if session.get(Profile, actor.subject) is not None:
            raise HTTPException(403)
        raise HTTPException(404)
    require_owner(actor, profile.id)
    if profile.status == "disabled" or profile.deletion_requested_at:
        raise HTTPException(403)
    return profile


OwnProfile = Annotated[Profile, Depends(own_profile)]


def active_profile(profile: OwnProfile, session: IdentitySession) -> Profile:
    if profile.status != "active":
        raise HTTPException(403)
    kinds = set(
        session.scalars(
            select(Consent.kind).where(Consent.profile_id == profile.id, Consent.version == POLICY)
        )
    )
    required = {"assent", "guardian"} if profile.minor else {"self"}
    if not required <= kinds:
        raise HTTPException(403)
    return profile


ActiveProfile = Annotated[Profile, Depends(active_profile)]


def require_roles(*allowed: Role) -> Callable[[Profile], Profile]:
    def check(profile: ActiveProfile) -> Profile:
        if profile.role not in allowed:
            raise HTTPException(403)
        return profile

    return check


def authorized_session(profile: ActiveProfile, session: IdentitySession) -> Session:
    return session


RequestSession = Annotated[Session, Depends(authorized_session)]
