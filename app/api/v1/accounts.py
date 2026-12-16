from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Response
from sqlalchemy import func
from sqlalchemy import update as sql_update
from sqlalchemy.dialects.postgresql import insert

from app.api.dependencies.authentication import Actor
from app.api.dependencies.authorization import (
    ActiveProfile,
    OwnProfile,
    Role,
    active_profile,
    own_profile,
)
from app.api.dependencies.database import IdentitySession
from app.core.errors import ErrorResponse
from app.modules.accounts.models import Consent, Profile
from app.modules.accounts.schemas import Changes, ProfileView, Registration

router = APIRouter(
    tags=["Accounts"],
    responses={
        code: {"model": ErrorResponse, "description": description}
        for code, description in {
            401: "Missing or invalid Supabase access token, or session no longer live",
            403: "Email unconfirmed, account restricted, or additional authorization required",
            404: "Verified user has no profile yet",
            422: "Invalid fields or missing deletion confirmation",
            503: "Identity provider configuration or signing keys unavailable",
        }.items()
    },
)


@router.post("/auth/bootstrap", response_model=ProfileView)
def bootstrap(actor: Actor, session: IdentitySession, registration: Registration) -> Profile:
    """Create once after email verification. Replays return the existing profile unchanged."""
    minor = registration.age_band == "under_18"
    status = (
        "pending_guardian"
        if minor
        else ("pending_coach" if registration.apply_for_coaching else "active")
    )
    created = session.scalar(
        insert(Profile)
        .values(
            id=actor.subject, display_name=registration.display_name, minor=minor, status=status
        )
        .on_conflict_do_nothing(index_elements=[Profile.id])
        .returning(Profile.id)
    )
    if created:
        session.execute(
            insert(Consent).values(
                profile_id=created,
                kind="assent" if minor else "self",
                version=registration.accepted_policy,
            )
        )
    profile = own_profile(actor, session)
    if created and registration.language != profile.language:
        profile.language = registration.language
        session.flush()
    return profile


@router.get("/auth/me", response_model=ProfileView)
def me(profile: OwnProfile, session: IdentitySession, workspace: Role | None = None) -> Profile:
    """Return the caller's profile. A workspace requires active consent and the matching role."""
    if profile.status == "active":
        active_profile(profile, session)
    if workspace and (profile.status != "active" or profile.role != workspace):
        raise HTTPException(403)
    return profile


@router.patch("/users/me", response_model=ProfileView)
def update(changes: Changes, profile: ActiveProfile, session: IdentitySession) -> Profile:
    """Update only an active caller's display name, language or timezone."""
    for field, value in changes.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    session.flush()
    return profile


@router.delete("/users/me", status_code=202, response_class=Response)
def request_deletion(
    profile: OwnProfile,
    session: IdentitySession,
    confirmation: Annotated[Literal["DELETE"], Header(alias="X-Confirm-Deletion")],
) -> Response:
    """Request operator deletion and block access. Requires sign-in within five minutes."""
    if not session.info["fresh"]:
        raise HTTPException(403)
    session.execute(
        sql_update(Profile).where(Profile.id == profile.id).values(deletion_requested_at=func.now())
    )
    return Response(status_code=202)
