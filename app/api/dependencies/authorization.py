"""Replace this denial with action- and resource-specific authorization dependencies."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException

from app.api.dependencies.authentication import verified_actor_id


def authorized_actor_id(actor_id: Annotated[UUID, Depends(verified_actor_id)]) -> UUID:
    raise HTTPException(status_code=403)
