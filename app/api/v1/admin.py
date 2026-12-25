from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import text

from app.api.dependencies.authorization import RequestSession, require_roles
from app.core.errors import ErrorResponse
from app.modules.admin import schemas as dto

router = APIRouter(
    prefix="/admin",
    tags=["Administration"],
    dependencies=[Depends(require_roles("admin"))],
    responses={code: {"model": ErrorResponse} for code in (401, 403, 409, 422)},
)
Offset = Annotated[int, Query(ge=0, le=10000000)]
Size = Annotated[int, Query(ge=1, le=100)]


@router.get("/stats")
def stats(session: RequestSession) -> dto.Stats:
    """Platform counts and the last seven days of logged training activity."""
    return dto.Stats.model_validate(
        session.execute(text("SELECT * FROM loadlens.admin_stats")).mappings().one()
    )


Search = Annotated[str, Query(max_length=100, pattern=r"^[^\x00-\x1f\x7f]*$")]
Archive = Literal["all", "active", "archived"]


def page[T: BaseModel](
    session: RequestSession,
    response: Response,
    model: type[T],
    source: str,
    order: str,
    offset: int,
    limit: int,
    **params: str,
) -> list[T]:
    # Only fixed view, filter and ordering expressions are supplied by the routes.
    total = session.scalar(text("SELECT count(*) FROM " + source), params)
    rows = session.execute(
        text("SELECT * FROM " + source + " ORDER BY " + order + " LIMIT :limit OFFSET :offset"),
        {**params, "limit": limit, "offset": offset},
    )
    response.headers["X-Total-Count"] = str(total or 0)
    return [model.model_validate(row) for row in rows.mappings()]


@router.get("/users")
def users(
    session: RequestSession,
    response: Response,
    offset: Offset = 0,
    limit: Size = 25,
    search: Search = "",
    review: Literal["all", "pending", "reviewed"] = "all",
    queue: Literal[
        "all",
        "pending_coach",
        "pending_guardian",
        "deletion",
        "disabled",
        "active",
        "pending",
        "reviewed",
    ] = "all",
) -> list[dto.User]:
    """Current policy consent kinds only. No evidence, provider or medical records."""
    return page(
        session,
        response,
        dto.User,
        """loadlens.admin_users WHERE
        (strpos(lower(display_name),lower(:search))>0 OR id::text=:search) AND
        (:review='all' OR (reviewed_at IS NOT NULL)=(:review='reviewed')) AND
        (:queue='all' OR (deletion_requested_at IS NOT NULL AND
         (:queue='deletion' OR (:queue='pending' AND reviewed_at IS NULL)
          OR (:queue='reviewed' AND reviewed_at IS NOT NULL)))
        OR (status=:queue AND deletion_requested_at IS NULL))""",
        "display_name,id",
        offset,
        limit,
        search=search,
        queue=queue,
        review=review,
    )


@router.get("/teams")
def teams(
    session: RequestSession,
    response: Response,
    offset: Offset = 0,
    limit: Size = 25,
    search: Search = "",
    status: Archive = "all",
) -> list[dto.Team]:
    return page(
        session,
        response,
        dto.Team,
        """loadlens.admin_teams WHERE
        (strpos(lower(name),lower(:search))>0 OR id::text=:search OR owner_id::text=:search
            OR strpos(lower(owner_name),lower(:search))>0
            OR strpos(lower(institution_name),lower(:search))>0)
        AND (:status='all' OR (archived_at IS NOT NULL)=(:status='archived'))""",
        "name,id",
        offset,
        limit,
        search=search,
        status=status,
    )


@router.get("/institutions")
def institutions(
    session: RequestSession,
    response: Response,
    offset: Offset = 0,
    limit: Size = 25,
    search: Search = "",
    status: Archive = "all",
) -> list[dto.Institution]:
    return page(
        session,
        response,
        dto.Institution,
        """loadlens.admin_institutions WHERE
        (strpos(lower(name),lower(:search))>0 OR id::text=:search)
        AND (:status='all' OR archived=(:status='archived'))""",
        "archived,name,id",
        offset,
        limit,
        search=search,
        status=status,
    )


@router.get("/audit")
def audit(
    session: RequestSession,
    response: Response,
    offset: Offset = 0,
    limit: Size = 25,
    search: Search = "",
    action: Search = "",
) -> list[dto.Event]:
    return page(
        session,
        response,
        dto.Event,
        """loadlens.admin_audit WHERE
        (:action='' OR action=:action) AND (strpos(lower(action),lower(:search))>0
        OR target_id::text=:search OR actor_id::text=:search)""",
        "recorded_at DESC,id",
        offset,
        limit,
        search=search,
        action=action,
    )


@router.post("/actions", status_code=204, response_class=Response)
def act(command: dto.Command, session: RequestSession) -> Response:
    """Apply one audited transition. Rejection retains athlete access. Null limits remove caps."""
    data = command.model_dump()
    ok = session.scalar(
        text("SELECT loadlens.admin_command(:cmd,:target,:label,:ref,:amount,:per_coach)"),
        {
            "cmd": command.action,
            "target": data.get("target"),
            "label": data.get("name"),
            "ref": data.get("evidence", data.get("institution_id")),
            "amount": data.get("accounts", data.get("athlete_limit")),
            "per_coach": data.get("teams_per_coach"),
        },
    )
    if not ok:
        raise HTTPException(409)
    return Response(status_code=204)
