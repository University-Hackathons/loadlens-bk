from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.dependencies.database import get_database
from app.core.errors import ErrorResponse
from app.db.session import Database

router = APIRouter(tags=["Health"])


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Ready(BaseModel):
    status: Literal["ready"] = "ready"


@router.get("/health", summary="Check that the API process is alive")
async def health() -> Health:
    return Health()


@router.get(
    "/ready",
    summary="Check connectivity and database runtime permissions",
    responses={503: {"model": ErrorResponse, "description": "Database unavailable or unsafe"}},
)
def ready(database: Annotated[Database, Depends(get_database)]) -> Ready:
    if not database.ready():
        raise HTTPException(status_code=503)
    return Ready()
