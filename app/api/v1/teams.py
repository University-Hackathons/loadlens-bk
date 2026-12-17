from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select, text, update

from app.api.dependencies.authorization import RequestSession, require_roles
from app.core.errors import ErrorResponse
from app.modules.accounts.models import Profile
from app.modules.teams import schemas as dto
from app.modules.teams import service
from app.modules.teams.models import Invitation, Team, Venue

router = APIRouter(
    prefix="/teams",
    tags=["Teams"],
    responses={
        code: {"model": ErrorResponse, "description": description}
        for code, description in {
            401: "Authentication required",
            403: "Account or role not permitted",
            404: "Not accessible or invitation invalid, expired or revoked",
            409: "Already a member or team full",
            422: "Invalid input",
        }.items()
    },
)
Coach = Annotated[Profile, Depends(require_roles("coach"))]
Athlete = Annotated[Profile, Depends(require_roles("athlete"))]
Participant = Annotated[Profile, Depends(require_roles("coach", "athlete"))]


def accessible_team(team_id: UUID, session: RequestSession, actor: Participant) -> Team:
    team = session.scalar(service.visible_teams(actor).where(Team.id == team_id))
    if team is None:
        raise HTTPException(404)
    return team


def owned_team(team_id: UUID, session: RequestSession, coach: Coach) -> Team:
    team = session.scalar(
        select(Team)
        .where(Team.id == team_id, Team.owner_id == coach.id, Team.archived_at.is_(None))
        .with_for_update()
    )
    if team is None:
        raise HTTPException(404)
    return team


Accessible = Annotated[Team, Depends(accessible_team)]
Owned = Annotated[Team, Depends(owned_team)]


@router.get("", response_model=list[dto.TeamView])
def list_teams(session: RequestSession, actor: Participant) -> list[Team]:
    """Return owned teams or active memberships. Each subsequent call uses an explicit team ID."""
    return list(session.scalars(service.visible_teams(actor).order_by(Team.name, Team.id)))


@router.post("", response_model=dto.TeamView, status_code=201)
def create_team(
    data: dto.TeamCreate, request: Request, session: RequestSession, coach: Coach
) -> Team:
    team = Team(
        **data.model_dump(),
        owner_id=coach.id,
        athlete_limit=request.app.state.settings.free_team_athlete_limit,
    )
    session.add(team)
    session.flush()
    return team


@router.post("/join", response_model=dto.TeamView)
def join_team(data: dto.Join, request: Request, session: RequestSession, athlete: Athlete) -> Team:
    """Redeem a code or complete invitation link. The last free seat is allocated atomically."""
    return service.join(session, data, request.app.state.settings.team_frontend_origin)


@router.get("/{team_id}")
def read_team(team: Accessible, session: RequestSession) -> dto.TeamDetail:
    name = session.scalar(text("SELECT loadlens.team_coach_name(:team)"), {"team": team.id})
    view = dto.TeamView.model_validate(team, from_attributes=True)
    return dto.TeamDetail(**view.model_dump(), coach_name=name)


@router.patch("/{team_id}", response_model=dto.TeamView)
def edit_team(team: Owned, data: dto.TeamPatch) -> Team:
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(team, key, value)
    return team


@router.delete("/{team_id}", status_code=204)
def archive_team(team: Owned) -> Response:
    """Archive the team, close active memberships and revoke all codes."""
    team.archived_at = datetime.now(UTC)
    return Response(status_code=204)


@router.get("/{team_id}/members")
def members(team_id: UUID, session: RequestSession, actor: Participant) -> list[dto.MemberView]:
    """Coaches see the roster and history. Athletes see only their own membership status."""
    rows = session.execute(text("SELECT * FROM loadlens.team_roster(:team)"), {"team": team_id})
    result = [dto.MemberView.model_validate(row) for row in rows.mappings()]
    if not result and (actor.role != "coach" or session.get(Team, team_id) is None):
        raise HTTPException(404)
    return result


def end_membership(team_id: UUID, athlete_id: UUID, session: RequestSession) -> Response:
    if not session.scalar(
        text("SELECT loadlens.end_membership(:team,:athlete)"),
        {"team": team_id, "athlete": athlete_id},
    ):
        raise HTTPException(404)
    return Response(status_code=204)


@router.delete("/{team_id}/members/me", status_code=204)
def leave_team(team_id: UUID, athlete: Athlete, session: RequestSession) -> Response:
    return end_membership(team_id, athlete.id, session)


@router.delete("/{team_id}/members/{athlete_id}", status_code=204)
def remove_athlete(team: Owned, athlete_id: UUID, session: RequestSession) -> Response:
    return end_membership(team.id, athlete_id, session)


@router.get("/{team_id}/invitations", response_model=list[dto.InvitationView])
def invitations(team: Owned, session: RequestSession) -> list[Invitation]:
    return list(
        session.scalars(
            select(Invitation)
            .where(Invitation.team_id == team.id)
            .order_by(Invitation.expires_at.desc())
        )
    )


@router.post("/{team_id}/invitations", status_code=201)
def create_invitation(
    team: Owned,
    request: Request,
    session: RequestSession,
    data: dto.InvitationCreate | None = None,
) -> dto.InvitationSecret:
    """Return the reusable code and link once. Default lifetime is 72 hours."""
    # Owned locks the team, so invalidating previous codes and issuing a replacement
    # is a single operation even with simultaneous joins or other invitation requests.
    if data and data.replace_active:
        now = datetime.now(UTC)
        session.execute(
            update(Invitation)
            .where(
                Invitation.team_id == team.id,
                Invitation.revoked_at.is_(None),
                Invitation.expires_at > now,
            )
            .values(revoked_at=now)
        )
    return service.issue(
        session,
        team.id,
        (data or dto.InvitationCreate()).expires_in_hours,
        request.app.state.settings.team_frontend_origin,
    )


@router.delete("/{team_id}/invitations/{invitation_id}", status_code=204)
def revoke_invitation(team: Owned, invitation_id: UUID, session: RequestSession) -> Response:
    item = session.get(Invitation, invitation_id)
    if not item or item.team_id != team.id:
        raise HTTPException(404)
    item.revoked_at = item.revoked_at or datetime.now(UTC)
    return Response(status_code=204)


@router.get("/{team_id}/venues", response_model=list[dto.VenueView])
def list_venues(team: Accessible, session: RequestSession) -> list[Venue]:
    return list(session.scalars(select(Venue).where(Venue.team_id == team.id).order_by(Venue.name)))


@router.post("/{team_id}/venues", response_model=dto.VenueView, status_code=201)
def add_venue(team: Owned, data: dto.VenueCreate, session: RequestSession) -> Venue:
    venue = Venue(team_id=team.id, **data.model_dump())
    session.add(venue)
    session.flush()
    return venue


def owned_venue(team: Owned, venue_id: UUID, session: RequestSession) -> Venue:
    venue = session.get(Venue, venue_id)
    if not venue or venue.team_id != team.id:
        raise HTTPException(404)
    return venue


@router.patch("/{team_id}/venues/{venue_id}", response_model=dto.VenueView)
def edit_venue(venue: Annotated[Venue, Depends(owned_venue)], data: dto.VenuePatch) -> Venue:
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(venue, key, value)
    return venue


@router.delete("/{team_id}/venues/{venue_id}", status_code=204)
def delete_venue(
    venue: Annotated[Venue, Depends(owned_venue)], session: RequestSession
) -> Response:
    session.delete(venue)
    return Response(status_code=204)
