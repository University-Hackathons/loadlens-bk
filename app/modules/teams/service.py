import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Select, select, text
from sqlalchemy.orm import Session

from app.modules.accounts.models import Profile
from app.modules.teams.models import Invitation, Membership, Team
from app.modules.teams.schemas import InvitationSecret, Join


def visible_teams(actor: Profile) -> Select[Team]:
    query = select(Team).where(Team.archived_at.is_(None))
    if actor.role == "coach":
        return query.where(Team.owner_id == actor.id)
    return query.join(Membership).where(
        Membership.athlete_id == actor.id, Membership.status == "active"
    )


def issue(session: Session, team_id: UUID, hours: int, origin: str) -> InvitationSecret:
    code = secrets.token_urlsafe(24)
    invitation = Invitation(
        team_id=team_id,
        digest=hashlib.sha256(code.encode()).hexdigest(),
        expires_at=datetime.now(UTC) + timedelta(hours=hours),
    )
    session.add(invitation)
    session.flush()
    return InvitationSecret(
        id=invitation.id,
        team_id=team_id,
        expires_at=invitation.expires_at,
        revoked_at=None,
        code=code,
        link=f"{origin}/join#invite={code}",
    )


def join(session: Session, data: Join, origin: str) -> Team:
    prefix = f"{origin}/join#invite="
    code = data.code or ""
    if data.link and data.link.startswith(prefix):
        code = data.link[len(prefix) :]
    if not re.fullmatch(r"[A-Za-z0-9_-]{32}", code):
        raise HTTPException(404)
    outcome = session.scalar(
        text("SELECT loadlens.join_team(:digest)"),
        {"digest": hashlib.sha256(code.encode()).hexdigest()},
    )
    match outcome:
        case "invalid":
            raise HTTPException(404)
        case "denied":
            raise HTTPException(403)
        case "duplicate":
            raise HTTPException(409)
        case "full":
            raise HTTPException(409)
    return session.scalars(select(Team).where(Team.id == UUID(outcome))).one()
